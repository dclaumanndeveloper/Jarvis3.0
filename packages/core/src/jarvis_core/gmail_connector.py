"""Conector Gmail / IMAP estritamente somente leitura (Fase 19.2).

- Escopo OAuth restrito a leitura (``gmail.readonly``); escopos de envio ou modificação são
  recusados explicitamente.
- Hosts IMAP exigem IMAPS (porta 993) validada via ``ssrf_guard.validate_public_https_url``.
- Analisa e-mails MIME com biblioteca padrão, mascara segredos via ``secret_scanner``, sinaliza
  injeção via ``prompt_injection`` e grava via ``ConnectorSyncEngine`` com ``untrusted_content``.
"""

from __future__ import annotations

import email
import html
import re
from email import policy

from .connector_sync import ConnectorSyncEngine, ConnectorSyncError
from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets
from .ssrf_guard import SSRFError, validate_public_https_url

GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
ALLOWED_GMAIL_SCOPES = frozenset(
    {
        GMAIL_READONLY_SCOPE,
        "openid",
        "email",
        "profile",
        "https://www.googleapis.com/auth/userinfo.email",
    }
)
MAX_MIME_BYTES = 10 * 1024 * 1024
_SCRIPT_STYLE_RE = re.compile(r"(?is)<(?:script|style)[^>]*>.*?</(?:script|style)>")
_TAG_RE = re.compile(r"<[^>]+>")


class GmailConnectorError(ValueError):
    """Erro de validação, escopo, host ou parsing no conector Gmail/IMAP."""


def validate_gmail_scopes(scopes: list[str] | tuple[str, ...] | set[str]) -> list[str]:
    """Permite apenas escopos de leitura do Gmail; recusa envio, rascunho ou escrita."""
    if not isinstance(scopes, (list, tuple, set)) or not scopes:
        raise GmailConnectorError("Informe escopos OAuth somente leitura do Gmail.")
    cleaned = [str(s).strip() for s in scopes if isinstance(s, str) and s.strip()]
    if GMAIL_READONLY_SCOPE not in cleaned:
        raise GmailConnectorError("Escopo obrigatório 'gmail.readonly' ausente.")
    disallowed = [s for s in cleaned if s not in ALLOWED_GMAIL_SCOPES]
    if disallowed:
        raise GmailConnectorError(
            f"Escopos de escrita ou envio não permitidos no conector Gmail: {disallowed[0]}"
        )
    return cleaned


def validate_imap_host(host: str, port: int = 993) -> str:
    """Exige IMAPS (porta 993) e nome DNS público bloqueado contra SSRF."""
    if isinstance(port, bool) or not isinstance(port, int) or port != 993:
        raise GmailConnectorError("Apenas IMAPS seguro na porta 993 é permitido.")
    if not isinstance(host, str) or not host.strip():
        raise GmailConnectorError("Informe um servidor IMAP público válido.")
    try:
        canonical = validate_public_https_url(f"https://{host.strip()}")
    except SSRFError as exc:
        raise GmailConnectorError(str(exc)) from exc
    return canonical.removeprefix("https://").rstrip("/")


def _strip_html(raw_html: str) -> str:
    no_scripts = _SCRIPT_STYLE_RE.sub(" ", raw_html or "")
    text = html.unescape(_TAG_RE.sub(" ", no_scripts))
    return " ".join(text.split())


def parse_mime_email(raw_bytes: bytes, *, external_id: str = "") -> dict:
    """Extrai assunto, remetente, corpo e anexos de MIME bruto marcando dado não confiável."""
    if not isinstance(raw_bytes, (bytes, bytearray)) or not raw_bytes:
        raise GmailConnectorError("Mensagem MIME vazia ou inválida.")
    if len(raw_bytes) > MAX_MIME_BYTES:
        raise GmailConnectorError("Mensagem MIME excede limite de 10 MiB.")

    msg = email.message_from_bytes(bytes(raw_bytes), policy=policy.default)
    subject = str(msg.get("subject") or "")[:400]
    sender = str(msg.get("from") or "")[:200]
    date_hdr = str(msg.get("date") or "")[:80]
    msg_id = str(external_id or msg.get("message-id") or "").strip()[:160]

    plain_parts: list[str] = []
    html_parts: list[str] = []
    attachments: list[dict] = []

    for part in msg.walk():
        if part.is_multipart():
            continue
        disp = part.get_content_disposition()
        ctype = part.get_content_type()
        filename = part.get_filename()
        if disp == "attachment" or filename:
            payload = part.get_payload(decode=True) or b""
            excerpt = ""
            if ctype.startswith("text/") and payload:
                excerpt = payload.decode("utf-8", errors="replace")[:2000]
            attachments.append(
                {
                    "filename": str(filename or "anexo.bin")[:180],
                    "mime_type": ctype,
                    "size_bytes": len(payload),
                    "text_excerpt": excerpt,
                }
            )
            continue
        try:
            body_val = part.get_content()
        except Exception:
            raw_part = part.get_payload(decode=True) or b""
            body_val = raw_part.decode("utf-8", errors="replace")
        text_val = body_val if isinstance(body_val, str) else str(body_val)
        if ctype == "text/plain":
            plain_parts.append(text_val)
        elif ctype == "text/html":
            html_parts.append(_strip_html(text_val))

    body_text = "\n\n".join(plain_parts).strip() or "\n\n".join(html_parts).strip()
    masked_subject, _ = mask_secrets(subject, include_pii=False)
    masked_body, _ = mask_secrets(body_text, include_pii=False)
    inj = inspect_untrusted_text(f"{masked_subject}\n{masked_body}", source="gmail_imap")
    return {
        "external_id": msg_id,
        "title": masked_subject or "(sem assunto)",
        "body_text": masked_body,
        "author": sender,
        "item_timestamp": date_hdr,
        "attachments": attachments,
        "injection_suspicious": bool(inj["suspicious"]),
        "injection_reasons": [s["kind"] for s in inj.get("signals", [])],
        "untrusted_content": True,
    }


def sync_gmail_pages(
    engine: ConnectorSyncEngine,
    connector_id: str,
    fetch_page,
    *,
    max_pages: int = 10,
) -> dict:
    """Sincroniza mensagens Gmail incrementalmente via ``historyId`` / página."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] != "gmail":
        raise GmailConnectorError("Conector Gmail não encontrado.")
    try:
        return engine.sync_pages(connector_id, fetch_page, max_pages=max_pages)
    except ConnectorSyncError as exc:
        raise GmailConnectorError(str(exc)) from exc


def sync_imap_pages(
    engine: ConnectorSyncEngine,
    connector_id: str,
    fetch_uid_page,
    *,
    max_pages: int = 10,
) -> dict:
    """Sincroniza mensagens IMAP incrementalmente via cursor ``UID``."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] != "imap":
        raise GmailConnectorError("Conector IMAP não encontrado.")
    try:
        return engine.sync_pages(connector_id, fetch_uid_page, max_pages=max_pages)
    except ConnectorSyncError as exc:
        raise GmailConnectorError(str(exc)) from exc


def summarize_inbox(
    engine: ConnectorSyncEngine,
    connector_id: str,
    *,
    limit: int = 20,
) -> dict:
    """Gera resumo determinístico somente leitura das mensagens sincronizadas no conector."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] not in {"gmail", "imap"}:
        raise GmailConnectorError("Conector Gmail/IMAP não encontrado.")
    items = engine.list_items(connector_id, limit=limit)
    messages = []
    injection_warnings = 0
    for item in items:
        if item["injection_suspicious"]:
            injection_warnings += 1
        messages.append(
            {
                "item_id": item["item_id"],
                "external_id": item["external_id"],
                "title": item["title"],
                "author": item["author"],
                "snippet": " ".join(item["body_text"].split())[:220],
                "item_timestamp": item["item_timestamp"],
                "injection_suspicious": item["injection_suspicious"],
                "untrusted_content": True,
            }
        )
    return {
        "connector_id": connector_id,
        "kind": conn_row["kind"],
        "read_only": True,
        "total_messages": len(messages),
        "injection_warnings": injection_warnings,
        "messages": messages,
        "untrusted_content": True,
    }
