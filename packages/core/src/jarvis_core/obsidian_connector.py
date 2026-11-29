"""Conector local somente leitura para cofres Obsidian (Fase 20.1).

- Lê apenas arquivos Markdown (``.md``) de uma pasta absoluta sem links simbólicos, pulando
  ``.obsidian/``, ``.git/``, nomes secretos e arquivos maiores que 5 MiB.
- Extrai frontmatter YAML simples (``title``, ``tags``) e referências ``[[wikilinks]]``,
  mascara segredos via ``secret_scanner``, analisa injeção via ``prompt_injection`` e persiste
  via ``ConnectorSyncEngine`` com deduplicação incremental por hash.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from .connector_sync import ConnectorSyncEngine, ConnectorSyncError
from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets

MAX_VAULT_FILE_BYTES = 5 * 1024 * 1024
MAX_VAULT_FILES = 500
_SECRET_NAME_RE = re.compile(
    r"(?:\.env(?:\.|$)|\.pem$|\.key$|\.p12$|\.pfx$|secret|credential|password)",
    re.I,
)
_WIKILINK_RE = re.compile(r"\[\[([^\]|#\n]+)")
_FRONTMATTER_RE = re.compile(r"\A---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n|\Z)", re.S)


class ObsidianConnectorError(ValueError):
    """Erro de validação ou leitura de cofre Obsidian local."""


def _parse_markdown_note(raw_text: str, rel_path: str, stem: str) -> dict:
    title = stem
    tags: list[str] = []
    body = raw_text

    fm_match = _FRONTMATTER_RE.match(raw_text)
    if fm_match:
        fm_block = fm_match.group(1)
        body = raw_text[fm_match.end() :]
        for line in fm_block.splitlines():
            stripped = line.strip()
            if stripped.lower().startswith("title:"):
                cand = stripped.split(":", 1)[1].strip().strip("\"'")
                if cand:
                    title = cand[:240]
            elif stripped.lower().startswith("tags:"):
                rest = stripped.split(":", 1)[1].strip().strip("[]")
                tags.extend(t.strip().strip("\"'") for t in rest.split(",") if t.strip())
            elif stripped.startswith("- ") and tags is not None:
                # Captures YAML list items when tags block precedes items.
                if "tags:" in fm_block.lower():
                    val = stripped[2:].strip().strip("\"'")
                    if val:
                        tags.append(val)

    wikilinks = list(dict.fromkeys(m.strip() for m in _WIKILINK_RE.findall(body) if m.strip()))
    meta_lines = []
    if tags:
        meta_lines.append("Tags: " + ", ".join(tags[:20]))
    if wikilinks:
        meta_lines.append("Links: " + ", ".join(wikilinks[:30]))
    combined_body = ("\n".join(meta_lines) + "\n\n" + body.strip()).strip() if meta_lines else body

    masked_title, _ = mask_secrets(title, include_pii=False)
    masked_body, _ = mask_secrets(combined_body, include_pii=False)
    inj = inspect_untrusted_text(f"{masked_title}\n{masked_body}", source="obsidian")
    return {
        "external_id": rel_path[:160],
        "title": masked_title or rel_path,
        "body_text": masked_body,
        "author": "obsidian_vault",
        "source_url": rel_path[:500],
        "tags": tags[:20],
        "wikilinks": wikilinks[:30],
        "injection_suspicious": bool(inj["suspicious"]),
        "untrusted_content": True,
    }


def sync_obsidian_vault(
    engine: ConnectorSyncEngine,
    connector_id: str,
    vault_path: Path | str,
    *,
    max_files: int = MAX_VAULT_FILES,
) -> dict:
    """Sincroniza notas Markdown de um cofre Obsidian local sem alterar os originais."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] != "obsidian":
        raise ObsidianConnectorError("Conector Obsidian não encontrado.")
    if isinstance(max_files, bool) or not isinstance(max_files, int) or not 1 <= max_files <= 500:
        raise ObsidianConnectorError("max_files deve ficar entre 1 e 500.")
    if isinstance(vault_path, str):
        if not vault_path.strip() or "\0" in vault_path:
            raise ObsidianConnectorError("Caminho do cofre Obsidian inválido.")
        root = Path(vault_path.strip())
    elif isinstance(vault_path, Path):
        root = vault_path
    else:
        raise ObsidianConnectorError("Caminho do cofre Obsidian inválido.")

    if not root.is_absolute() or root.is_symlink() or not root.is_dir():
        raise ObsidianConnectorError("Informe uma pasta absoluta existente para o cofre Obsidian.")

    resolved_root = root.resolve()
    eligible: list[Path] = []
    skipped = {"secret_name": 0, "oversized": 0, "symlink": 0, "hidden_dir": 0}
    stack: list[Path] = [resolved_root]
    seen_dirs: set[Path] = set()

    while stack and len(eligible) < max_files:
        current = stack.pop()
        if current.is_symlink():
            skipped["symlink"] += 1
            continue
        rcurr = current.resolve()
        if rcurr in seen_dirs:
            continue
        seen_dirs.add(rcurr)
        try:
            entries = sorted(current.iterdir(), key=lambda p: p.name.casefold())
        except OSError:
            continue
        for entry in entries:
            if entry.is_symlink():
                skipped["symlink"] += 1
                continue
            if entry.is_dir():
                if entry.name.startswith(".") or entry.name in {
                    ".obsidian",
                    ".git",
                    "node_modules",
                }:
                    skipped["hidden_dir"] += 1
                    continue
                stack.append(entry)
            elif entry.is_file():
                if _SECRET_NAME_RE.search(entry.name):
                    skipped["secret_name"] += 1
                    continue
                if entry.suffix.lower() != ".md":
                    continue
                if entry.stat().st_size > MAX_VAULT_FILE_BYTES:
                    skipped["oversized"] += 1
                    continue
                eligible.append(entry)
                if len(eligible) >= max_files:
                    break

    items: list[dict] = []
    vault_hash = hashlib.sha256()
    for note_path in eligible:
        rel = note_path.relative_to(resolved_root).as_posix()
        raw_text = note_path.read_text(encoding="utf-8", errors="replace")
        vault_hash.update(f"{rel}:{hashlib.sha256(raw_text.encode('utf-8')).hexdigest()}".encode())
        items.append(_parse_markdown_note(raw_text, rel, note_path.stem))

    cursor = vault_hash.hexdigest()[:24]
    try:
        stats = engine.sync_pages(
            connector_id,
            lambda _cur: {"items": items, "next_cursor": cursor, "has_more": False},
            max_pages=1,
            max_items=MAX_VAULT_FILES,
        )
    except ConnectorSyncError as exc:
        raise ObsidianConnectorError(str(exc)) from exc
    return {**stats, "read_only": True, "skipped": skipped, "notes_scanned": len(items)}
