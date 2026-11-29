"""Conector Notion estritamente somente leitura e com lista autorizada (Fase 20.2).

- Restringe endpoints a ``https://api.notion.com/v1/...`` via ``ssrf_guard``.
- Exige lista não vazia de ``allowed_page_ids`` ou ``allowed_database_ids``; páginas e bancos
  fora da lista são pulados.
- Extrai propriedades/blocos de texto, mascara segredos via ``secret_scanner``, sinaliza
  ``prompt_injection`` e grava checkpoints ``next_cursor`` no ``ConnectorSyncEngine``.
"""

from __future__ import annotations

from .connector_sync import ConnectorSyncEngine, ConnectorSyncError
from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets
from .ssrf_guard import SSRFError, validate_public_https_url


class NotionConnectorError(ValueError):
    """Erro de validação, escopo ou sincronização do conector Notion."""


def validate_notion_url(url: str) -> str:
    """Aceita somente URLs HTTPS em ``https://api.notion.com/v1/...``."""
    try:
        canonical = validate_public_https_url(url)
    except SSRFError as exc:
        raise NotionConnectorError(str(exc)) from exc
    if not canonical.startswith("https://api.notion.com/v1/"):
        raise NotionConnectorError(
            "Somente endpoints https://api.notion.com/v1/ são aceitos."
        )
    return canonical


def _extract_notion_title(entry: dict) -> str:
    props = entry.get("properties")
    if isinstance(props, dict):
        for val in props.values():
            if not isinstance(val, dict):
                continue
            if val.get("type") == "title" and isinstance(val.get("title"), list):
                text = "".join(
                    str(seg.get("plain_text") or "")
                    for seg in val["title"]
                    if isinstance(seg, dict)
                ).strip()
                if text:
                    return text[:300]
    if isinstance(entry.get("title"), str) and entry["title"].strip():
        return entry["title"].strip()[:300]
    return str(entry.get("id") or "Página Notion")[:300]


def _extract_notion_text(entry: dict) -> str:
    chunks: list[str] = []
    if isinstance(entry.get("text_content"), str):
        chunks.append(entry["text_content"])
    blocks = entry.get("blocks")
    if isinstance(blocks, list):
        for block in blocks[:200]:
            if not isinstance(block, dict):
                continue
            btype = str(block.get("type") or "")
            inner = block.get(btype) if btype and isinstance(block.get(btype), dict) else block
            rich = inner.get("rich_text")
            if isinstance(rich, list):
                line = "".join(
                    str(seg.get("plain_text") or "")
                    for seg in rich
                    if isinstance(seg, dict)
                ).strip()
                if line:
                    chunks.append(line)
            elif isinstance(block.get("plain_text"), str):
                chunks.append(block["plain_text"])
    return "\n".join(chunks).strip()


def sync_notion_authorized(
    engine: ConnectorSyncEngine,
    connector_id: str,
    fetch_page,
    *,
    allowed_page_ids: tuple[str, ...] | list[str] = (),
    allowed_database_ids: tuple[str, ...] | list[str] = (),
    max_pages: int = 10,
) -> dict:
    """Sincroniza apenas páginas/bancos do Notion explicitamente autorizados."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] != "notion":
        raise NotionConnectorError("Conector Notion não encontrado.")
    pages = {str(pid).strip() for pid in allowed_page_ids if str(pid).strip()}
    dbs = {str(did).strip() for did in allowed_database_ids if str(did).strip()}
    if not pages and not dbs:
        raise NotionConnectorError(
            "Informe ao menos um ID autorizado em allowed_page_ids/allowed_database_ids."
        )

    skipped_unauthorized = 0

    def _adapter(cursor: str) -> dict:
        nonlocal skipped_unauthorized
        page = fetch_page(cursor)
        if not isinstance(page, dict):
            raise NotionConnectorError("Resposta de página do Notion inválida.")
        raw = page.get("results") if "results" in page else page.get("items") or []
        if not isinstance(raw, list):
            raise NotionConnectorError("Lista de resultados do Notion inválida.")

        normalized: list[dict] = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            obj_id = str(entry.get("id") or "").strip()[:160]
            if not obj_id:
                continue
            parent = entry.get("parent") if isinstance(entry.get("parent"), dict) else {}
            parent_db = str(parent.get("database_id") or "").strip()
            parent_page = str(parent.get("page_id") or "").strip()
            if (
                obj_id not in pages
                and obj_id not in dbs
                and parent_db not in dbs
                and parent_page not in pages
            ):
                skipped_unauthorized += 1
                continue

            title = _extract_notion_title(entry)
            body = _extract_notion_text(entry)
            masked_title, _ = mask_secrets(title, include_pii=False)
            masked_body, _ = mask_secrets(body, include_pii=False)
            inj = inspect_untrusted_text(f"{masked_title}\n{masked_body}", source="notion")
            normalized.append(
                {
                    "external_id": obj_id,
                    "title": masked_title or obj_id,
                    "body_text": masked_body,
                    "author": "notion",
                    "source_url": str(entry.get("url") or "")[:500],
                    "item_timestamp": str(entry.get("last_edited_time") or "")[:64],
                    "injection_suspicious": bool(inj["suspicious"]),
                    "untrusted_content": True,
                }
            )

        next_cursor = page.get("next_cursor")
        has_more = bool(page.get("has_more", False) and next_cursor)
        return {
            "items": normalized,
            "next_cursor": str(next_cursor or cursor),
            "has_more": has_more,
        }

    try:
        stats = engine.sync_pages(connector_id, _adapter, max_pages=max_pages)
    except ConnectorSyncError as exc:
        raise NotionConnectorError(str(exc)) from exc
    return {
        **stats,
        "read_only": True,
        "skipped_unauthorized": skipped_unauthorized,
    }


def list_synced_notion_pages(
    engine: ConnectorSyncEngine,
    connector_id: str,
    *,
    limit: int = 50,
) -> dict:
    """Lista páginas sincronizadas do Notion com marcação de dado não confiável."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] != "notion":
        raise NotionConnectorError("Conector Notion não encontrado.")
    items = engine.list_items(connector_id, limit=limit)
    return {
        "connector_id": connector_id,
        "kind": "notion",
        "read_only": True,
        "total_pages": len(items),
        "pages": [
            {
                "item_id": item["item_id"],
                "external_id": item["external_id"],
                "title": item["title"],
                "excerpt": " ".join(item["body_text"].split())[:240],
                "source_url": item["source_url"],
                "edited_at": item["item_timestamp"],
                "injection_suspicious": item["injection_suspicious"],
                "untrusted_content": True,
            }
            for item in items
        ],
        "untrusted_content": True,
    }
