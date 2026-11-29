"""Conector de e-mail Outlook / Microsoft 365 estritamente somente leitura (Fase 19.3).

- Permite apenas escopos de leitura (``Mail.Read`` / ``User.Read`` / ``offline_access``),
  recusando ``Mail.Send`` ou ``Mail.ReadWrite``.
- Restringe URLs de API exclusivamente a ``https://graph.microsoft.com/v1.0/...`` validadas
  contra SSRF via ``ssrf_guard.validate_public_https_url``.
- Normaliza mensagens do Microsoft Graph com ``secret_scanner``, ``prompt_injection`` e cursor
  delta (``@odata.nextLink`` / ``@odata.deltaLink``).
"""

from __future__ import annotations

from .connector_sync import ConnectorSyncEngine, ConnectorSyncError
from .gmail_connector import _strip_html
from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets
from .ssrf_guard import SSRFError, validate_public_https_url

OUTLOOK_READ_SCOPE = "Mail.Read"
OUTLOOK_READONLY_SCOPES = frozenset(
    {
        OUTLOOK_READ_SCOPE,
        "https://graph.microsoft.com/Mail.Read",
        "User.Read",
        "offline_access",
        "openid",
        "profile",
        "email",
    }
)


class OutlookMailError(ValueError):
    """Erro de validação, escopo ou sincronização no conector Outlook Mail."""


def validate_outlook_scopes(scopes: list[str] | tuple[str, ...] | set[str]) -> list[str]:
    """Permite apenas escopos de leitura do Outlook; recusa envio ou escrita."""
    if not isinstance(scopes, (list, tuple, set)) or not scopes:
        raise OutlookMailError("Informe escopos OAuth somente leitura do Outlook.")
    cleaned = [str(s).strip() for s in scopes if isinstance(s, str) and s.strip()]
    if not any(s in {OUTLOOK_READ_SCOPE, "https://graph.microsoft.com/Mail.Read"} for s in cleaned):
        raise OutlookMailError("Escopo obrigatório 'Mail.Read' ausente.")
    disallowed = [s for s in cleaned if s not in OUTLOOK_READONLY_SCOPES]
    if disallowed:
        raise OutlookMailError(
            f"Escopo de escrita ou não autorizado no Outlook Mail: {disallowed[0]}"
        )
    return cleaned


def validate_graph_url(url: str) -> str:
    """Aceita somente endpoints públicos HTTPS ``https://graph.microsoft.com/v1.0/...``."""
    try:
        canonical = validate_public_https_url(url)
    except SSRFError as exc:
        raise OutlookMailError(str(exc)) from exc
    if not canonical.startswith("https://graph.microsoft.com/v1.0/"):
        raise OutlookMailError("Somente endpoints https://graph.microsoft.com/v1.0/ são aceitos.")
    return canonical


def normalize_graph_message(msg: dict) -> dict:
    """Converte mensagem do Microsoft Graph em item sanitizado para o motor de sincronização."""
    if not isinstance(msg, dict):
        raise OutlookMailError("Mensagem do Microsoft Graph inválida.")
    ext_id = str(msg.get("id") or "").strip()[:160]
    if not ext_id:
        raise OutlookMailError("Mensagem Graph sem identificador.")
    subject = str(msg.get("subject") or "")[:400]
    sender = ""
    from_obj = msg.get("from")
    if isinstance(from_obj, dict):
        addr = from_obj.get("emailAddress")
        if isinstance(addr, dict):
            sender = str(addr.get("address") or addr.get("name") or "")[:200]
    body_obj = msg.get("body") if isinstance(msg.get("body"), dict) else {}
    ctype = str(body_obj.get("contentType") or "text").casefold()
    raw_content = str(body_obj.get("content") or msg.get("bodyPreview") or "")
    body_text = _strip_html(raw_content) if ctype == "html" else raw_content.strip()

    masked_subject, _ = mask_secrets(subject, include_pii=False)
    masked_body, _ = mask_secrets(body_text, include_pii=False)
    inj = inspect_untrusted_text(f"{masked_subject}\n{masked_body}", source="outlook_mail")

    raw_atts = msg.get("attachments") or []
    attachments = []
    if isinstance(raw_atts, list):
        for att in raw_atts[:5]:
            if not isinstance(att, dict):
                continue
            attachments.append(
                {
                    "filename": str(att.get("name") or "anexo.bin")[:180],
                    "mime_type": str(att.get("contentType") or "application/octet-stream")[:120],
                    "size_bytes": int(att.get("size") or 0),
                    "text_excerpt": str(att.get("text_excerpt") or "")[:2000],
                }
            )

    return {
        "external_id": ext_id,
        "title": masked_subject or "(sem assunto)",
        "body_text": masked_body,
        "author": sender,
        "item_timestamp": str(msg.get("receivedDateTime") or "")[:64],
        "source_url": str(msg.get("webLink") or "")[:500],
        "attachments": attachments,
        "injection_suspicious": bool(inj["suspicious"]),
        "injection_reasons": [s["kind"] for s in inj.get("signals", [])],
        "untrusted_content": True,
    }


def sync_outlook_delta(
    engine: ConnectorSyncEngine,
    connector_id: str,
    fetch_delta_page,
    *,
    max_pages: int = 10,
) -> dict:
    """Sincroniza mensagens Outlook incrementalmente via ``@odata.nextLink`` / ``deltaLink``."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] != "outlook_mail":
        raise OutlookMailError("Conector Outlook Mail não encontrado.")

    def _adapter(cursor: str) -> dict:
        if cursor:
            validate_graph_url(cursor)
        page = fetch_delta_page(cursor)
        if not isinstance(page, dict):
            raise OutlookMailError("Resposta Graph inválida.")
        raw_items = page.get("value") if "value" in page else page.get("items") or []
        if not isinstance(raw_items, list):
            raise OutlookMailError("Lista de mensagens Graph inválida.")
        normalized = [normalize_graph_message(m) for m in raw_items]
        next_link = page.get("@odata.nextLink")
        delta_link = page.get("@odata.deltaLink")
        next_cursor = str(next_link or delta_link or cursor)
        if next_cursor and next_cursor != cursor:
            validate_graph_url(next_cursor)
        return {
            "items": normalized,
            "next_cursor": next_cursor,
            "has_more": bool(next_link),
        }

    try:
        return engine.sync_pages(connector_id, _adapter, max_pages=max_pages)
    except ConnectorSyncError as exc:
        raise OutlookMailError(str(exc)) from exc


def summarize_outlook_inbox(
    engine: ConnectorSyncEngine,
    connector_id: str,
    *,
    limit: int = 20,
) -> dict:
    """Resumo determinístico somente leitura de mensagens Outlook sincronizadas."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] != "outlook_mail":
        raise OutlookMailError("Conector Outlook Mail não encontrado.")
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
        "kind": "outlook_mail",
        "read_only": True,
        "total_messages": len(messages),
        "injection_warnings": injection_warnings,
        "messages": messages,
        "untrusted_content": True,
    }
