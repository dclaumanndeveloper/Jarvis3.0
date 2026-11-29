"""Conector Apple Notes via exportação local somente leitura (Fase 20.3).

- Suporta pasta exportada ou arquivo único (``.zip``, ``.json``, ``.html``, ``.htm``, ``.txt``,
  ``.md``) em caminho absoluto (compatível com Windows).
- Bloqueia links simbólicos, traversal ``..`` dentro de arquivos ZIP, tamanho descomprimido
  acima de 16 MiB e nomes secretos.
- Remove tags HTML/scripts, mascara segredos via ``secret_scanner``, sinaliza
  ``prompt_injection`` e grava no ``ConnectorSyncEngine`` sem alterar os originais.
"""

from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path

from .connector_sync import ConnectorSyncEngine, ConnectorSyncError
from .gmail_connector import _strip_html
from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets

MAX_EXPORT_BYTES = 16 * 1024 * 1024
MAX_NOTES = 500
_SUPPORTED_EXTS = frozenset({".html", ".htm", ".txt", ".md", ".json"})
_SECRET_NAME_RE = re.compile(
    r"(?:\.env(?:\.|$)|\.pem$|\.key$|\.p12$|\.pfx$|secret|credential|password)",
    re.I,
)


class AppleNotesConnectorError(ValueError):
    """Erro de validação ou importação de exportações do Apple Notes."""


def _make_note_item(external_id: str, title: str, raw_body: str, *, is_html: bool = False) -> dict:
    clean_body = _strip_html(raw_body) if is_html else raw_body.strip()
    masked_title, _ = mask_secrets(title[:300], include_pii=False)
    masked_body, _ = mask_secrets(clean_body, include_pii=False)
    inj = inspect_untrusted_text(f"{masked_title}\n{masked_body}", source="apple_notes")
    return {
        "external_id": external_id[:160],
        "title": masked_title or external_id[:160],
        "body_text": masked_body,
        "author": "apple_notes_export",
        "source_url": external_id[:500],
        "injection_suspicious": bool(inj["suspicious"]),
        "untrusted_content": True,
    }


def _parse_json_export(raw_bytes: bytes, source_label: str) -> list[dict]:
    try:
        data = json.loads(raw_bytes.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise AppleNotesConnectorError("Arquivo JSON de exportação Apple Notes inválido.") from exc
    if isinstance(data, list):
        entries = data
    elif isinstance(data, dict):
        entries = data.get("notes")
    else:
        entries = []
    if not isinstance(entries, list):
        raise AppleNotesConnectorError("Formato JSON de Apple Notes não reconhecido.")
    out: list[dict] = []
    for idx, entry in enumerate(entries[:MAX_NOTES]):
        if not isinstance(entry, dict):
            continue
        nid = str(entry.get("id") or f"{source_label}#{idx}")[:160]
        title = str(entry.get("title") or nid)
        body = str(entry.get("body") or entry.get("text") or "")
        out.append(_make_note_item(nid, title, body, is_html="<" in body and ">" in body))
    return out


def _read_single_file(name: str, raw_bytes: bytes) -> list[dict]:
    ext = Path(name).suffix.lower()
    if ext == ".json":
        return _parse_json_export(raw_bytes, name)
    text = raw_bytes.decode("utf-8", errors="replace")
    title = Path(name).stem
    return [_make_note_item(name, title, text, is_html=ext in {".html", ".htm"})]


def sync_apple_notes_export(
    engine: ConnectorSyncEngine,
    connector_id: str,
    export_path: Path | str,
    *,
    max_notes: int = MAX_NOTES,
) -> dict:
    """Importa notas de uma pasta local ou pacote ZIP/JSON/HTML do Apple Notes."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] != "apple_notes":
        raise AppleNotesConnectorError("Conector apple_notes não encontrado.")
    if isinstance(max_notes, bool) or not isinstance(max_notes, int) or not 1 <= max_notes <= 500:
        raise AppleNotesConnectorError("max_notes deve ficar entre 1 e 500.")
    if isinstance(export_path, str):
        if not export_path.strip() or "\0" in export_path:
            raise AppleNotesConnectorError("Caminho de exportação inválido.")
        target = Path(export_path.strip())
    elif isinstance(export_path, Path):
        target = export_path
    else:
        raise AppleNotesConnectorError("Caminho de exportação inválido.")

    if not target.is_absolute() or target.is_symlink() or not target.exists():
        raise AppleNotesConnectorError("Informe um arquivo ou pasta absoluta existente.")

    items: list[dict] = []
    skipped = {"secret_name": 0, "oversized": 0, "symlink": 0}
    digest = hashlib.sha256()

    if target.is_file():
        ext = target.suffix.lower()
        if ext == ".zip":
            if target.stat().st_size > MAX_EXPORT_BYTES:
                raise AppleNotesConnectorError("Arquivo ZIP excede limite de 16 MiB.")
            total_uncompressed = 0
            try:
                with zipfile.ZipFile(target, "r") as zf:
                    for info in sorted(zf.infolist(), key=lambda i: i.filename.casefold()):
                        if info.is_dir():
                            continue
                        parts = Path(info.filename).parts
                        if ".." in parts or Path(info.filename).is_absolute():
                            raise AppleNotesConnectorError("Caminho inseguro dentro do ZIP.")
                        fname = Path(info.filename).name
                        if _SECRET_NAME_RE.search(fname):
                            skipped["secret_name"] += 1
                            continue
                        if Path(fname).suffix.lower() not in _SUPPORTED_EXTS:
                            continue
                        if info.file_size > MAX_EXPORT_BYTES:
                            skipped["oversized"] += 1
                            continue
                        with zf.open(info, "r") as handle:
                            raw = handle.read(MAX_EXPORT_BYTES - total_uncompressed + 1)
                        total_uncompressed += len(raw)
                        if total_uncompressed > MAX_EXPORT_BYTES:
                            raise AppleNotesConnectorError(
                                "Conteúdo descomprimido do ZIP excede 16 MiB."
                            )
                        digest.update(hashlib.sha256(raw).digest())
                        items.extend(_read_single_file(info.filename, raw))
                        if len(items) >= max_notes:
                            break
            except (zipfile.BadZipFile, OSError) as exc:
                raise AppleNotesConnectorError("Não foi possível ler o arquivo ZIP.") from exc
        elif ext in _SUPPORTED_EXTS:
            if _SECRET_NAME_RE.search(target.name):
                raise AppleNotesConnectorError("Nome de arquivo sensível recusado.")
            if target.stat().st_size > MAX_EXPORT_BYTES:
                raise AppleNotesConnectorError("Arquivo excede limite de 16 MiB.")
            raw = target.read_bytes()
            digest.update(hashlib.sha256(raw).digest())
            items.extend(_read_single_file(target.name, raw))
        else:
            raise AppleNotesConnectorError("Formato de exportação Apple Notes não suportado.")
    elif target.is_dir():
        resolved_root = target.resolve()
        for entry in sorted(resolved_root.rglob("*"), key=lambda p: str(p).casefold()):
            if entry.is_symlink():
                skipped["symlink"] += 1
                continue
            if not entry.is_file():
                continue
            if _SECRET_NAME_RE.search(entry.name):
                skipped["secret_name"] += 1
                continue
            if entry.suffix.lower() not in _SUPPORTED_EXTS:
                continue
            if entry.stat().st_size > MAX_EXPORT_BYTES:
                skipped["oversized"] += 1
                continue
            raw = entry.read_bytes()
            digest.update(hashlib.sha256(raw).digest())
            rel = entry.relative_to(resolved_root).as_posix()
            items.extend(_read_single_file(rel, raw))
            if len(items) >= max_notes:
                break

    bounded = items[:max_notes]
    cursor = digest.hexdigest()[:24]
    try:
        stats = engine.sync_pages(
            connector_id,
            lambda _cur: {"items": bounded, "next_cursor": cursor, "has_more": False},
            max_pages=1,
            max_items=MAX_NOTES,
        )
    except ConnectorSyncError as exc:
        raise AppleNotesConnectorError(str(exc)) from exc
    return {**stats, "read_only": True, "notes_imported": len(bounded), "skipped": skipped}
