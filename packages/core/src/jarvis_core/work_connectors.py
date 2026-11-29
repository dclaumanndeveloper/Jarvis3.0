"""Conectores somente leitura de trabalho: Granola, Dropbox e GitHub (Fase 20.4).

- Granola: notas de reunião somente leitura com detecção de injection e mascaramento.
- Dropbox: endpoints ``api.dropboxapi.com/2/`` / ``content.dropboxapi.com/2/`` via ``ssrf_guard``,
  exigindo ``allowed_prefixes`` explícito e pulando nomes secretos ou arquivos ``> 20 MiB``.
- GitHub Notifications: escopo estritamente ``notifications`` / ``read:user``, endpoints
  ``api.github.com`` via ``ssrf_guard`` e cursor ``Last-Modified`` / ``page``.
"""

from __future__ import annotations

import re

from .connector_sync import ConnectorSyncEngine, ConnectorSyncError
from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets
from .ssrf_guard import SSRFError, validate_public_https_url

MAX_DROPBOX_BYTES = 20 * 1024 * 1024
ALLOWED_GITHUB_SCOPES = frozenset({"notifications", "read:user", "user:email"})
_SECRET_NAME_RE = re.compile(
    r"(?:\.env(?:\.|$)|\.pem$|\.key$|\.p12$|\.pfx$|secret|credential|password)",
    re.I,
)


class WorkConnectorError(ValueError):
    """Erro de validação, escopo ou sincronização em conectores de trabalho."""


def validate_dropbox_url(url: str) -> str:
    """Aceita apenas URLs HTTPS da API v2 oficial do Dropbox."""
    try:
        canonical = validate_public_https_url(url)
    except SSRFError as exc:
        raise WorkConnectorError(str(exc)) from exc
    if not (
        canonical.startswith("https://api.dropboxapi.com/2/")
        or canonical.startswith("https://content.dropboxapi.com/2/")
    ):
        raise WorkConnectorError("Somente endpoints https://api|content.dropboxapi.com/2/ aceitos.")
    return canonical


def validate_github_url(url: str) -> str:
    """Aceita apenas URLs HTTPS da API oficial ``https://api.github.com/...``."""
    try:
        canonical = validate_public_https_url(url)
    except SSRFError as exc:
        raise WorkConnectorError(str(exc)) from exc
    if not canonical.startswith("https://api.github.com/"):
        raise WorkConnectorError("Somente endpoints https://api.github.com/ são aceitos.")
    return canonical


def validate_github_scopes(scopes: list[str] | tuple[str, ...] | set[str]) -> list[str]:
    """Permite apenas escopos de leitura de notificações/perfil no GitHub."""
    if not isinstance(scopes, (list, tuple, set)) or not scopes:
        raise WorkConnectorError("Informe escopos somente leitura do GitHub.")
    cleaned = [str(s).strip() for s in scopes if isinstance(s, str) and s.strip()]
    if "notifications" not in cleaned:
        raise WorkConnectorError("Escopo obrigatório 'notifications' ausente.")
    disallowed = [s for s in cleaned if s not in ALLOWED_GITHUB_SCOPES]
    if disallowed:
        raise WorkConnectorError(
            f"Escopo de escrita ou amplo não permitido no GitHub: {disallowed[0]}"
        )
    return cleaned


def sync_granola_notes(
    engine: ConnectorSyncEngine,
    connector_id: str,
    fetch_page,
    *,
    max_pages: int = 10,
) -> dict:
    """Sincroniza atas/notas de reunião do Granola em modo somente leitura."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] != "granola":
        raise WorkConnectorError("Conector Granola não encontrado.")

    def _adapter(cursor: str) -> dict:
        page = fetch_page(cursor)
        if not isinstance(page, dict):
            raise WorkConnectorError("Resposta Granola inválida.")
        raw = page.get("notes") if "notes" in page else page.get("items") or []
        if not isinstance(raw, list):
            raise WorkConnectorError("Lista de notas Granola inválida.")
        normalized = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            nid = str(entry.get("id") or "").strip()[:160]
            if not nid:
                continue
            title = str(entry.get("title") or nid)[:300]
            body = str(entry.get("summary") or entry.get("transcript") or "")
            masked_title, _ = mask_secrets(title, include_pii=False)
            masked_body, _ = mask_secrets(body, include_pii=False)
            inj = inspect_untrusted_text(f"{masked_title}\n{masked_body}", source="granola")
            normalized.append(
                {
                    "external_id": nid,
                    "title": masked_title or nid,
                    "body_text": masked_body,
                    "author": str(entry.get("organizer") or "granola")[:200],
                    "item_timestamp": str(entry.get("created_at") or "")[:64],
                    "injection_suspicious": bool(inj["suspicious"]),
                    "untrusted_content": True,
                }
            )
        next_cur = page.get("next_cursor")
        return {
            "items": normalized,
            "next_cursor": str(next_cur or cursor),
            "has_more": bool(next_cur),
        }

    try:
        return {**engine.sync_pages(connector_id, _adapter, max_pages=max_pages), "read_only": True}
    except ConnectorSyncError as exc:
        raise WorkConnectorError(str(exc)) from exc


def sync_dropbox_authorized(
    engine: ConnectorSyncEngine,
    connector_id: str,
    fetch_page,
    *,
    allowed_prefixes: tuple[str, ...] | list[str] = (),
    max_pages: int = 10,
) -> dict:
    """Sincroniza arquivos do Dropbox restritos a prefixos explicitamente autorizados."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] != "dropbox":
        raise WorkConnectorError("Conector Dropbox não encontrado.")
    prefixes = tuple(
        str(p).strip().casefold() for p in allowed_prefixes if isinstance(p, str) and p.strip()
    )
    if not prefixes:
        raise WorkConnectorError("Informe ao menos um prefixo autorizado em allowed_prefixes.")

    skipped = {"unauthorized": 0, "secret_name": 0, "oversized": 0}

    def _adapter(cursor: str) -> dict:
        page = fetch_page(cursor)
        if not isinstance(page, dict):
            raise WorkConnectorError("Resposta Dropbox inválida.")
        raw = page.get("entries") if "entries" in page else page.get("items") or []
        if not isinstance(raw, list):
            raise WorkConnectorError("Lista de entradas Dropbox inválida.")
        normalized = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            path_display = str(entry.get("path_display") or entry.get("name") or "").strip()
            ext_id = str(entry.get("id") or path_display).strip()[:160]
            if not ext_id or not path_display:
                continue
            if not any(path_display.casefold().startswith(pref) for pref in prefixes):
                skipped["unauthorized"] += 1
                continue
            if _SECRET_NAME_RE.search(path_display):
                skipped["secret_name"] += 1
                continue
            size = int(entry.get("size") or 0)
            if size > MAX_DROPBOX_BYTES:
                skipped["oversized"] += 1
                continue
            raw_text = str(entry.get("text_content") or "")
            masked_title, _ = mask_secrets(path_display[:300], include_pii=False)
            masked_body, _ = mask_secrets(raw_text, include_pii=False)
            inj = inspect_untrusted_text(f"{masked_title}\n{masked_body}", source="dropbox")
            normalized.append(
                {
                    "external_id": ext_id,
                    "title": masked_title or ext_id,
                    "body_text": masked_body,
                    "author": "dropbox",
                    "source_url": path_display[:500],
                    "item_timestamp": str(entry.get("server_modified") or "")[:64],
                    "injection_suspicious": bool(inj["suspicious"]),
                    "untrusted_content": True,
                }
            )
        has_more = bool(page.get("has_more", False))
        next_cur = str(page.get("cursor") or cursor)
        return {"items": normalized, "next_cursor": next_cur, "has_more": has_more}

    try:
        stats = engine.sync_pages(connector_id, _adapter, max_pages=max_pages)
    except ConnectorSyncError as exc:
        raise WorkConnectorError(str(exc)) from exc
    return {**stats, "read_only": True, "skipped": skipped}


def sync_github_notifications(
    engine: ConnectorSyncEngine,
    connector_id: str,
    fetch_page,
    *,
    max_pages: int = 10,
) -> dict:
    """Sincroniza notificações do GitHub em modo somente leitura."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] != "github_notifications":
        raise WorkConnectorError("Conector GitHub Notifications não encontrado.")

    def _adapter(cursor: str) -> dict:
        page = fetch_page(cursor)
        if not isinstance(page, dict):
            raise WorkConnectorError("Resposta de notificações GitHub inválida.")
        raw = page.get("notifications") if "notifications" in page else page.get("items") or []
        if not isinstance(raw, list):
            raise WorkConnectorError("Lista de notificações GitHub inválida.")
        normalized = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            nid = str(entry.get("id") or "").strip()[:160]
            if not nid:
                continue
            subj = entry.get("subject") if isinstance(entry.get("subject"), dict) else {}
            repo = entry.get("repository") if isinstance(entry.get("repository"), dict) else {}
            repo_name = str(repo.get("full_name") or "")[:120]
            title = str(subj.get("title") or entry.get("title") or nid)[:300]
            reason = str(entry.get("reason") or "")[:64]
            body = f"[{repo_name}] {reason}: {title}".strip()
            masked_title, _ = mask_secrets(title, include_pii=False)
            masked_body, _ = mask_secrets(body, include_pii=False)
            inj = inspect_untrusted_text(f"{masked_title}\n{masked_body}", source="github_notif")
            normalized.append(
                {
                    "external_id": nid,
                    "title": masked_title or nid,
                    "body_text": masked_body,
                    "author": repo_name or "github",
                    "source_url": str(subj.get("url") or "")[:500],
                    "item_timestamp": str(entry.get("updated_at") or "")[:64],
                    "injection_suspicious": bool(inj["suspicious"]),
                    "untrusted_content": True,
                }
            )
        next_cur = page.get("next_cursor") or page.get("last_modified") or cursor
        return {
            "items": normalized,
            "next_cursor": str(next_cur),
            "has_more": bool(page.get("has_more", False)),
        }

    try:
        return {**engine.sync_pages(connector_id, _adapter, max_pages=max_pages), "read_only": True}
    except ConnectorSyncError as exc:
        raise WorkConnectorError(str(exc)) from exc


def list_work_items(
    engine: ConnectorSyncEngine,
    connector_id: str,
    *,
    limit: int = 50,
) -> dict:
    """Lista itens sincronizados de conectores Granola, Dropbox ou GitHub."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] not in {"granola", "dropbox", "github_notifications"}:
        raise WorkConnectorError("Conector de trabalho não encontrado.")
    items = engine.list_items(connector_id, limit=limit)
    return {
        "connector_id": connector_id,
        "kind": conn_row["kind"],
        "read_only": True,
        "total": len(items),
        "items": items,
        "untrusted_content": True,
    }
