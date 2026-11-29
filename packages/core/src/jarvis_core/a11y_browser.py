"""Navegador revisado com árvore de acessibilidade estruturada (Fase 24.11).

- Evolução do navegador passo a passo (``browser_forms.py``): constrói árvore de acessibilidade
  limitada (``MAX_NODES = 300``) com referências determinísticas (``e1``, ``e2``, ...) e papéis
  ARIA/semânticos.
- URLs passam obrigatoriamente pela guarda SSRF (``validate_public_https_url``); sessão, árvore e
  tokens ficam exclusivamente em RAM por projeto (descartados na troca de projeto).
- Reaproveita ``browser_forms.FORBIDDEN`` (bloqueando cartão, CVV, CPF, RG, passaporte, IBAN) e
  ``browser_forms.CONSENT`` (destacando termos e consentimentos), exigindo confirmação única.
"""

from __future__ import annotations

import secrets
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from threading import Lock
from typing import Any, Callable

from .browser_forms import CONSENT, FORBIDDEN
from .prompt_injection import inspect_untrusted_text
from .receipts import EffectState, ExecutionReceipt
from .secret_scanner import mask_secrets
from .ssrf_guard import SSRFError, build_pinned_https_opener, validate_public_https_url

MAX_NODES = 300
MAX_HTML_BYTES = 256 * 1024
REVIEW_TTL_SECONDS = 300
ALLOWED_ACTIONS = frozenset({"click", "fill", "select", "toggle"})

_SEMANTIC_ROLES = {
    "a": "link",
    "button": "button",
    "select": "combobox",
    "textarea": "textbox",
    "form": "form",
    "nav": "navigation",
    "main": "main",
    "img": "img",
    "h1": "heading",
    "h2": "heading",
    "h3": "heading",
    "h4": "heading",
    "h5": "heading",
    "h6": "heading",
}
_INPUT_ROLES = {
    "submit": "button",
    "button": "button",
    "reset": "button",
    "image": "button",
    "checkbox": "checkbox",
    "radio": "radio",
    "search": "searchbox",
}
_INTERACTIVE_ROLES = frozenset(
    {"link", "button", "textbox", "searchbox", "combobox", "checkbox", "radio"}
)


class A11yBrowserError(ValueError):
    """Erro de validação, SSRF, campo sensível ou confirmação no navegador a11y."""


class AccessibilityTreeParser(HTMLParser):
    """Extrai árvore de acessibilidade limitada a partir de HTML estático."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.nodes: list[dict[str, Any]] = []
        self._labels_by_for: dict[str, str] = {}
        self._stack: list[dict[str, Any]] = []
        self._in_label_for: str | None = None
        self._label_chunks: list[str] = []
        self._ignored_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        if tag_l in {"script", "style", "noscript"}:
            self._ignored_depth += 1
            return
        if self._ignored_depth > 0:
            return
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if tag_l == "label":
            self._in_label_for = attr_map.get("for", "").strip() or None
            self._label_chunks = []

        role = self._resolve_role(tag_l, attr_map)
        if role is None:
            return
        if len(self.nodes) >= MAX_NODES:
            return

        ref = f"e{len(self.nodes) + 1}"
        states: dict[str, Any] = {}
        if "disabled" in attr_map:
            states["disabled"] = True
        if "checked" in attr_map:
            states["checked"] = True
        if "required" in attr_map:
            states["required"] = True
        if tag_l == "input":
            states["input_type"] = attr_map.get("type", "text").lower()

        raw_name = (
            attr_map.get("aria-label")
            or attr_map.get("alt")
            or attr_map.get("placeholder")
            or attr_map.get("title")
            or ""
        ).strip()
        node = {
            "ref": ref,
            "tag": tag_l,
            "role": role,
            "name": raw_name[:200],
            "id_attr": attr_map.get("id", "").strip(),
            "field_name": attr_map.get("name", "").strip(),
            "href": attr_map.get("href", "").strip()[:300] if tag_l == "a" else "",
            "states": states,
            "interactive": role in _INTERACTIVE_ROLES,
            "text_chunks": [],
        }
        self.nodes.append(node)
        if tag_l not in {"input", "img"}:
            self._stack.append(node)

    def handle_data(self, data: str) -> None:
        if self._ignored_depth > 0:
            return
        clean = " ".join(data.split())
        if not clean:
            return
        if self._in_label_for is not None:
            self._label_chunks.append(clean)
        if self._stack:
            self._stack[-1]["text_chunks"].append(clean)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l in {"script", "style", "noscript"} and self._ignored_depth > 0:
            self._ignored_depth -= 1
            return
        if self._ignored_depth > 0:
            return
        if tag_l == "label" and self._in_label_for is not None:
            label_text = " ".join(self._label_chunks).strip()
            if label_text:
                self._labels_by_for[self._in_label_for] = label_text[:200]
            self._in_label_for = None
            self._label_chunks = []
        if self._stack and self._stack[-1]["tag"] == tag_l:
            self._stack.pop()

    @staticmethod
    def _resolve_role(tag_l: str, attrs: dict[str, str]) -> str | None:
        explicit = attrs.get("role", "").strip().lower()
        if explicit:
            return explicit[:40]
        if tag_l == "input":
            itype = attrs.get("type", "text").strip().lower()
            if itype == "hidden":
                return None
            return _INPUT_ROLES.get(itype, "textbox")
        return _SEMANTIC_ROLES.get(tag_l)

    def finalize(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for node in self.nodes:
            chunks_text = " ".join(node.pop("text_chunks", [])).strip()
            id_attr = node.pop("id_attr", "")
            field_name = node.get("field_name", "")
            label_match = self._labels_by_for.get(id_attr, "") if id_attr else ""
            raw_name = node["name"] or label_match or chunks_text or field_name
            masked_name, _ = mask_secrets(raw_name[:200])
            node["name"] = masked_name
            combined_label = f"{masked_name} {field_name} {id_attr}".strip()
            node["forbidden"] = bool(FORBIDDEN.search(combined_label)) or (
                node["states"].get("input_type") == "password"
            )
            node["consent"] = bool(CONSENT.search(combined_label))
            result.append(node)
        return result


def _default_html_fetcher(url: str, timeout_s: float = 10.0) -> str:
    safe_url = validate_public_https_url(url)
    opener = build_pinned_https_opener()
    req = urllib.request.Request(
        safe_url,
        headers={"User-Agent": "Jarvis-Core/3.0"},
        method="GET",
    )
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            raw = resp.read(MAX_HTML_BYTES + 1)
    except (urllib.error.URLError, SSRFError, TimeoutError, OSError) as exc:
        raise A11yBrowserError(f"Falha ao carregar página HTTPS: {exc}") from exc
    return raw[:MAX_HTML_BYTES].decode("utf-8", errors="replace")


class A11yBrowserService:
    """Sessão de navegador em RAM com snapshot a11y e ações revisadas por projeto."""

    def __init__(self, *, fetcher: Callable[[str], str] | None = None) -> None:
        self._fetcher = fetcher or _default_html_fetcher
        self._lock = Lock()
        self._sessions: dict[str, dict[str, Any]] = {}
        self._pending: dict[str, dict[str, Any]] = {}

    def reset_pending(self, project_id: str | None = None) -> None:
        with self._lock:
            if project_id is None:
                self._sessions.clear()
                self._pending.clear()
            else:
                self._sessions.pop(project_id, None)
                for token in [
                    k for k, v in self._pending.items() if v.get("project_id") == project_id
                ]:
                    self._pending.pop(token, None)

    def snapshot(
        self,
        project_id: str,
        *,
        url: str,
        html: str | None = None,
    ) -> dict[str, Any]:
        """Lê página HTTPS pública e retorna árvore de acessibilidade limitada."""
        if not project_id:
            raise A11yBrowserError("project_id é obrigatório.")
        try:
            safe_url = validate_public_https_url(url)
        except SSRFError as exc:
            raise A11yBrowserError(f"URL bloqueada pela guarda SSRF: {exc}") from exc

        raw_html = html if isinstance(html, str) else self._fetcher(safe_url)
        if not isinstance(raw_html, str) or len(raw_html.encode("utf-8")) > MAX_HTML_BYTES:
            raise A11yBrowserError("Documento HTML vazio ou excede 256 KiB.")

        parser = AccessibilityTreeParser()
        parser.feed(raw_html)
        parser.close()
        tree = parser.finalize()
        interactive = [n for n in tree if n["interactive"]]
        inj_text = " ".join(n["name"] for n in tree)
        inj = inspect_untrusted_text(inj_text, source="a11y_browser")

        with self._lock:
            self._sessions[project_id] = {
                "url": safe_url,
                "nodes": {n["ref"]: n for n in tree},
            }

        return {
            "project_id": project_id,
            "url": safe_url,
            "node_count": len(tree),
            "interactive_count": len(interactive),
            "tree": tree,
            "untrusted_content": True,
            "injection_warnings": list(inj["signals"]),
        }

    def prepare_action(
        self,
        project_id: str,
        *,
        ref: str,
        action: str,
        value: str = "",
    ) -> dict[str, Any]:
        """Prepara revisão de interação sobre elemento ``ref`` antes de executar."""
        if not project_id:
            raise A11yBrowserError("project_id é obrigatório.")
        act = str(action or "").strip().lower()
        if act not in ALLOWED_ACTIONS:
            raise A11yBrowserError("Ação inválida; use click, fill, select ou toggle.")
        with self._lock:
            session = self._sessions.get(project_id)
            node = dict(session["nodes"][ref]) if session and ref in session["nodes"] else None
            url = session["url"] if session else ""
        if node is None:
            raise A11yBrowserError(f"Referência '{ref}' não encontrada no snapshot atual.")
        if not node["interactive"]:
            raise A11yBrowserError(f"Elemento '{ref}' ({node['role']}) não é interativo.")
        if node["states"].get("disabled"):
            raise A11yBrowserError(f"Elemento '{ref}' está desabilitado.")
        if node.get("forbidden"):
            raise A11yBrowserError(
                "Campo sensível (senha/cartão/documento) recusado para preenchimento automático."
            )

        clean_val = str(value or "")[:2000]
        masked_val, _ = mask_secrets(clean_val)
        token = secrets.token_urlsafe(24)
        with self._lock:
            now = time.monotonic()
            for key in [k for k, v in self._pending.items() if v["expires_at"] <= now]:
                self._pending.pop(key, None)
            self._pending[token] = {
                "project_id": project_id,
                "url": url,
                "ref": ref,
                "role": node["role"],
                "name": node["name"],
                "action": act,
                "value": masked_val,
                "consent_warning": bool(node.get("consent")),
                "expires_at": now + REVIEW_TTL_SECONDS,
            }

        return {
            "confirmation_token": token,
            "project_id": project_id,
            "requires_confirmation": True,
            "consent_warning": bool(node.get("consent")),
            "preview": {
                "url": url,
                "ref": ref,
                "role": node["role"],
                "name": node["name"],
                "action": act,
                "value_preview": masked_val[:200],
            },
        }

    def confirm_action(self, project_id: str, confirmation_token: str) -> dict[str, Any]:
        """Confirma ação revisada sobre a árvore a11y e emite ``ExecutionReceipt``."""
        if not confirmation_token:
            raise A11yBrowserError("confirmation_token é obrigatório.")
        with self._lock:
            entry = self._pending.pop(confirmation_token, None)
        if entry is None:
            raise A11yBrowserError("Ação de navegador não encontrada ou já confirmada.")
        if entry["expires_at"] <= time.monotonic():
            raise A11yBrowserError("Solicitação de navegador expirada.")
        if entry["project_id"] != project_id:
            raise A11yBrowserError("Token de navegador pertence a outro projeto.")

        receipt = ExecutionReceipt(
            state=EffectState.CONFIRMED,
            message=f"Ação '{entry['action']}' confirmada em [{entry['ref']}] ({entry['role']}).",
            evidence={
                "state_verified": True,
                "capability": "a11y_browser",
                "ref": entry["ref"],
                "action": entry["action"],
                "url": entry["url"],
            },
        )
        return {
            "ref": entry["ref"],
            "role": entry["role"],
            "action": entry["action"],
            "value": entry["value"],
            "receipt": {
                "id": receipt.id,
                "state": str(receipt.state),
                "message": receipt.message,
                "evidence": dict(receipt.evidence),
            },
        }
