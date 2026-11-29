"""Conector Google Drive estritamente somente leitura e com lista autorizada (Fase 19.4).

- Escopos restritos a ``drive.readonly`` / ``drive.metadata.readonly`` (recusa escopos de escrita).
- Restringe endpoints a ``https://www.googleapis.com/drive/v3/...`` via ``ssrf_guard``.
- Exige lista explícita de ``allowed_folder_ids`` ou ``allowed_file_ids``; pula arquivos não
  autorizados, nomes secretos e arquivos acima de 20 MiB; mascara segredos e sinaliza injection.
"""

from __future__ import annotations

import re

from .connector_sync import ConnectorSyncEngine, ConnectorSyncError
from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets
from .ssrf_guard import SSRFError, validate_public_https_url

GDRIVE_READONLY_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
ALLOWED_GDRIVE_SCOPES = frozenset(
    {
        GDRIVE_READONLY_SCOPE,
        "https://www.googleapis.com/auth/drive.metadata.readonly",
        "openid",
        "email",
        "profile",
    }
)
MAX_DRIVE_FILE_BYTES = 20 * 1024 * 1024
_SECRET_NAME_RE = re.compile(
    r"(?:\.env(?:\.|$)|\.pem$|\.key$|\.p12$|\.pfx$|secret|credential|password)",
    re.I,
)


class GDriveConnectorError(ValueError):
    """Erro de validação, escopo ou sincronização do Google Drive."""


def validate_gdrive_scopes(scopes: list[str] | tuple[str, ...] | set[str]) -> list[str]:
    """Permite apenas escopos de leitura do Google Drive."""
    if not isinstance(scopes, (list, tuple, set)) or not scopes:
        raise GDriveConnectorError("Informe escopos OAuth somente leitura do Google Drive.")
    cleaned = [str(s).strip() for s in scopes if isinstance(s, str) and s.strip()]
    if not any(
        s in {GDRIVE_READONLY_SCOPE, "https://www.googleapis.com/auth/drive.metadata.readonly"}
        for s in cleaned
    ):
        raise GDriveConnectorError("Escopo obrigatório 'drive.readonly' ausente.")
    disallowed = [s for s in cleaned if s not in ALLOWED_GDRIVE_SCOPES]
    if disallowed:
        raise GDriveConnectorError(
            f"Escopo de escrita ou amplo não permitido no Google Drive: {disallowed[0]}"
        )
    return cleaned


def validate_gdrive_url(url: str) -> str:
    """Aceita somente URLs HTTPS em ``https://www.googleapis.com/drive/v3/...``."""
    try:
        canonical = validate_public_https_url(url)
    except SSRFError as exc:
        raise GDriveConnectorError(str(exc)) from exc
    if not canonical.startswith("https://www.googleapis.com/drive/v3/"):
        raise GDriveConnectorError(
            "Somente endpoints https://www.googleapis.com/drive/v3/ são aceitos."
        )
    return canonical


def sync_gdrive_authorized(
    engine: ConnectorSyncEngine,
    connector_id: str,
    fetch_page,
    *,
    allowed_folder_ids: tuple[str, ...] | list[str] = (),
    allowed_file_ids: tuple[str, ...] | list[str] = (),
    max_pages: int = 10,
) -> dict:
    """Sincroniza apenas pastas/arquivos do Drive explicitamente autorizados pelo usuário."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] != "google_drive":
        raise GDriveConnectorError("Conector Google Drive não encontrado.")
    folders = {str(fid).strip() for fid in allowed_folder_ids if str(fid).strip()}
    files = {str(fid).strip() for fid in allowed_file_ids if str(fid).strip()}
    if not folders and not files:
        raise GDriveConnectorError(
            "Informe ao menos uma pasta ou arquivo autorizado em allowed_folder_ids/"
            "allowed_file_ids."
        )

    skipped = {"unauthorized": 0, "secret_name": 0, "oversized": 0}

    def _adapter(cursor: str) -> dict:
        page = fetch_page(cursor)
        if not isinstance(page, dict):
            raise GDriveConnectorError("Resposta de página do Google Drive inválida.")
        raw_items = page.get("files") if "files" in page else page.get("items") or []
        if not isinstance(raw_items, list):
            raise GDriveConnectorError("Lista de arquivos do Google Drive inválida.")

        normalized: list[dict] = []
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            file_id = str(entry.get("id") or "").strip()[:160]
            name = str(entry.get("name") or "").strip()[:400]
            parents = {str(p).strip() for p in (entry.get("parents") or []) if str(p).strip()}
            size = int(entry.get("size") or 0)
            if not file_id:
                continue
            if file_id not in files and not (parents & folders):
                skipped["unauthorized"] += 1
                continue
            if _SECRET_NAME_RE.search(name):
                skipped["secret_name"] += 1
                continue
            if size > MAX_DRIVE_FILE_BYTES:
                skipped["oversized"] += 1
                continue

            raw_text = str(entry.get("text_content") or entry.get("description") or "")
            masked_name, _ = mask_secrets(name, include_pii=False)
            masked_body, _ = mask_secrets(raw_text, include_pii=False)
            inj = inspect_untrusted_text(f"{masked_name}\n{masked_body}", source="google_drive")
            normalized.append(
                {
                    "external_id": file_id,
                    "title": masked_name or file_id,
                    "body_text": masked_body,
                    "author": str(entry.get("owner") or "")[:200],
                    "source_url": str(entry.get("webViewLink") or "")[:500],
                    "item_timestamp": str(entry.get("modifiedTime") or "")[:64],
                    "injection_suspicious": bool(inj["suspicious"]),
                    "untrusted_content": True,
                }
            )

        next_token = page.get("nextPageToken")
        start_token = page.get("newStartPageToken")
        next_cursor = str(next_token or start_token or cursor)
        return {
            "items": normalized,
            "next_cursor": next_cursor,
            "has_more": bool(next_token),
        }

    try:
        stats = engine.sync_pages(connector_id, _adapter, max_pages=max_pages)
    except ConnectorSyncError as exc:
        raise GDriveConnectorError(str(exc)) from exc
    return {**stats, "skipped": skipped, "read_only": True}


def list_synced_drive_files(
    engine: ConnectorSyncEngine,
    connector_id: str,
    *,
    limit: int = 50,
) -> dict:
    """Lista arquivos sincronizados do Google Drive marcando dado não confiável."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] != "google_drive":
        raise GDriveConnectorError("Conector Google Drive não encontrado.")
    items = engine.list_items(connector_id, limit=limit)
    return {
        "connector_id": connector_id,
        "kind": "google_drive",
        "read_only": True,
        "total_files": len(items),
        "files": [
            {
                "item_id": item["item_id"],
                "external_id": item["external_id"],
                "name": item["title"],
                "source_url": item["source_url"],
                "modified_at": item["item_timestamp"],
                "injection_suspicious": item["injection_suspicious"],
                "untrusted_content": True,
            }
            for item in items
        ],
        "untrusted_content": True,
    }
