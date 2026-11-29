"""Índice local de documentos por pasta com FTS5 e chunking 512/64 sob revisão (Fase 18.1).

- Suporta texto, Markdown, código, PDF (leitor passivo ``pdf_reader``) e arquivos Office OOXML
  (``.docx``, ``.pptx``, ``.xlsx``) exclusivamente com biblioteca padrão.
- Pula symlinks, diretórios internos/dependências, arquivos com indício de segredo, arquivos acima
  de 20 MiB e binários (byte NUL nos primeiros 8 KiB).
- Todo trecho é dividido em janelas de ~512 tokens com sobreposição de 64 tokens, passa pelo
  mascaramento de segredos e pelo detector de injeção e fica marcado como ``untrusted_content``.
- Toda mutação (adicionar pasta, reindexar por SHA-256 ou remover pasta) exige prévia e
  confirmação de uso único via ``ReviewedRoutes``.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
import time
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from fnmatch import fnmatch
from pathlib import Path
from threading import Lock
from typing import Iterator
from xml.etree import ElementTree as ET

from .pdf_reader import PdfError, read_pdf
from .prompt_injection import inspect_untrusted_text
from .receipts import EffectState, ExecutionReceipt
from .secret_scanner import mask_secrets

DB_FILE = "documents.sqlite3"
SCHEMA_VERSION = 1
MAX_FOLDERS = 20
MAX_FILES_PER_FOLDER = 500
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_OFFICE_UNCOMPRESSED = 16 * 1024 * 1024
CHUNK_TOKENS = 512
CHUNK_OVERLAP = 64
MAX_CHUNKS_PER_FILE = 400
MAX_PENDING = 4
REVIEW_TTL_S = 300

_SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".jarvis-vault",
        "target",
        "dist",
        "build",
        ".artifacts",
    }
)

_SECRET_PATTERNS = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.kdbx",
    "*.ovpn",
    "id_rsa*",
    "id_ed25519*",
    "id_ecdsa*",
    "*secret*",
    "*credential*",
    "*password*",
    "*.sqlite*",
    "*.db",
)

_TEXT_EXTS = frozenset(
    {
        ".txt",
        ".md",
        ".markdown",
        ".rst",
        ".csv",
        ".tsv",
        ".log",
        ".json",
        ".toml",
        ".yaml",
        ".yml",
        ".ini",
        ".cfg",
        ".html",
        ".htm",
        ".xml",
        ".sql",
        ".py",
        ".js",
        ".jsx",
        ".ts",
        ".tsx",
        ".mjs",
        ".cjs",
        ".rs",
        ".c",
        ".h",
        ".cpp",
        ".hpp",
        ".go",
        ".java",
        ".rb",
        ".php",
        ".sh",
        ".ps1",
        ".css",
    }
)
_OFFICE_EXTS = frozenset({".docx", ".pptx", ".xlsx"})
_SUPPORTED_EXTS = _TEXT_EXTS | {".pdf"} | _OFFICE_EXTS
_TOKEN_RE = re.compile(r"\S+")


class DocumentIndexError(ValueError):
    """Erro seguro e legível de validação ou leitura de documentos."""


def _is_secret_name(name: str) -> bool:
    lowered = name.casefold()
    return any(fnmatch(lowered, pat) for pat in _SECRET_PATTERNS)


def _chunk_tokens(text: str, *, size: int = CHUNK_TOKENS, overlap: int = CHUNK_OVERLAP) -> list:
    tokens = _TOKEN_RE.findall(text)
    if not tokens:
        return []
    step = max(1, size - overlap)
    chunks: list[tuple[int, int, str]] = []
    idx = 0
    chunk_idx = 0
    while idx < len(tokens) and chunk_idx < MAX_CHUNKS_PER_FILE:
        window = tokens[idx : idx + size]
        chunks.append((chunk_idx, len(window), " ".join(window)))
        if idx + size >= len(tokens):
            break
        idx += step
        chunk_idx += 1
    return chunks


def _extract_office_text(path: Path, ext: str) -> str:
    parts: list[str] = []
    total_read = 0
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = sorted(zf.namelist())
            if ext == ".docx":
                targets = [
                    n
                    for n in names
                    if n == "word/document.xml"
                    or (n.startswith("word/header") and n.endswith(".xml"))
                    or (n.startswith("word/footer") and n.endswith(".xml"))
                ]
            elif ext == ".pptx":
                targets = [
                    n for n in names if n.startswith("ppt/slides/slide") and n.endswith(".xml")
                ]
            else:
                targets = [n for n in names if n == "xl/sharedStrings.xml"] + [
                    n
                    for n in names
                    if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
                ]
            for name in targets[:100]:
                info = zf.getinfo(name)
                if ".." in Path(name).parts or info.file_size > MAX_OFFICE_UNCOMPRESSED:
                    raise DocumentIndexError("Arquivo Office excede limite seguro de extração.")
                with zf.open(info, "r") as handle:
                    raw = handle.read(MAX_OFFICE_UNCOMPRESSED - total_read + 1)
                total_read += len(raw)
                if total_read > MAX_OFFICE_UNCOMPRESSED:
                    raise DocumentIndexError("Arquivo Office excede teto descomprimido de 16 MiB.")
                try:
                    root = ET.fromstring(raw)
                except ET.ParseError as exc:
                    raise DocumentIndexError("XML interno de documento Office inválido.") from exc
                text = " ".join(t.strip() for t in root.itertext() if t and t.strip())
                if text:
                    parts.append(text)
    except (zipfile.BadZipFile, OSError) as exc:
        raise DocumentIndexError("Não foi possível ler o arquivo Office.") from exc
    return "\n\n".join(parts)


def _extract_file_text(path: Path) -> tuple[str, str]:
    """Lê texto e devolve ``(sha256_hex, extracted_text)`` ou levanta ``DocumentIndexError``."""
    if path.is_symlink() or not path.is_file():
        raise DocumentIndexError("Link simbólico ou arquivo inválido.")
    size = path.stat().st_size
    if size <= 0 or size > MAX_FILE_BYTES:
        raise DocumentIndexError("Arquivo vazio ou maior que 20 MiB.")
    ext = path.suffix.lower()
    if ext not in _SUPPORTED_EXTS:
        raise DocumentIndexError("Extensão não suportada.")

    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        head = stream.read(8192)
        if ext in _TEXT_EXTS and b"\x00" in head:
            raise DocumentIndexError("Arquivo binário recusado.")
        hasher.update(head)
        while block := stream.read(65536):
            hasher.update(block)
    digest_hex = hasher.hexdigest()

    if ext == ".pdf":
        try:
            pdf_out = read_pdf(path, max_pages=100)
        except PdfError as exc:
            raise DocumentIndexError(str(exc)) from None
        return digest_hex, str(pdf_out.get("text", ""))
    if ext in _OFFICE_EXTS:
        return digest_hex, _extract_office_text(path, ext)
    raw = path.read_bytes()
    return digest_hex, raw.decode("utf-8", errors="replace")


def _scan_folder(root: Path, *, recursive: bool = True) -> tuple[list[Path], dict[str, int]]:
    skipped = {"secret": 0, "binary": 0, "oversized": 0, "symlink": 0, "unsupported": 0}
    eligible: list[Path] = []
    stack: list[Path] = [root]
    seen_dirs: set[Path] = set()

    while stack:
        current = stack.pop()
        if current.is_symlink():
            skipped["symlink"] += 1
            continue
        resolved = current.resolve()
        if resolved in seen_dirs:
            continue
        seen_dirs.add(resolved)
        try:
            entries = sorted(current.iterdir(), key=lambda p: p.name.casefold())
        except OSError:
            continue
        for entry in entries:
            if entry.is_symlink():
                skipped["symlink"] += 1
                continue
            if entry.is_dir():
                if entry.name in _SKIP_DIRS or entry.name.startswith("."):
                    continue
                if recursive:
                    stack.append(entry)
                continue
            if not entry.is_file():
                continue
            if _is_secret_name(entry.name):
                skipped["secret"] += 1
                continue
            ext = entry.suffix.lower()
            if ext not in _SUPPORTED_EXTS:
                skipped["unsupported"] += 1
                continue
            try:
                size = entry.stat().st_size
            except OSError:
                continue
            if size <= 0 or size > MAX_FILE_BYTES:
                skipped["oversized"] += 1
                continue
            if ext in _TEXT_EXTS:
                try:
                    with entry.open("rb") as fh:
                        if b"\x00" in fh.read(8192):
                            skipped["binary"] += 1
                            continue
                except OSError:
                    continue
            eligible.append(entry)
            if len(eligible) >= MAX_FILES_PER_FOLDER:
                return eligible, skipped
    return eligible, skipped


class DocumentIndex:
    """Executor revisado da capacidade ``documents`` com persistência SQLite + FTS5."""

    def __init__(self, workspace: Path, *, clock=time.monotonic) -> None:
        self.workspace = Path(workspace)
        if not self.workspace.is_absolute():
            raise DocumentIndexError("Workspace de documentos deve usar caminho absoluto.")
        self.db_path = self.workspace / DB_FILE
        self._clock = clock
        self._lock = Lock()
        self._pending: dict[str, dict] = {}
        self._last_skipped: dict[str, int] = {}
        self._initialize()

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn: sqlite3.Connection | None = None
        try:
            if self.db_path.is_symlink():
                raise DocumentIndexError("Banco de documentos não pode ser link simbólico.")
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            yield conn
        except sqlite3.Error as exc:
            raise DocumentIndexError("Falha ao acessar banco local de documentos.") from exc
        finally:
            if conn is not None:
                conn.close()

    def _initialize(self) -> None:
        self.workspace.mkdir(parents=True, exist_ok=True)
        with self._connection() as conn, conn:
            conn.execute("PRAGMA journal_mode = WAL")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise DocumentIndexError("Banco de documentos criado por versão mais nova.")
            if version == 0:
                conn.executescript(
                    """
                    CREATE TABLE doc_folders (
                        id TEXT PRIMARY KEY,
                        path TEXT NOT NULL UNIQUE,
                        recursive INTEGER NOT NULL,
                        added_at TEXT NOT NULL,
                        last_indexed_at TEXT NOT NULL
                    );
                    CREATE TABLE doc_files (
                        id TEXT PRIMARY KEY,
                        folder_id TEXT NOT NULL REFERENCES doc_folders(id) ON DELETE CASCADE,
                        rel_path TEXT NOT NULL,
                        abs_path TEXT NOT NULL,
                        sha256 TEXT NOT NULL,
                        ext TEXT NOT NULL,
                        size_bytes INTEGER NOT NULL,
                        chunk_count INTEGER NOT NULL,
                        updated_at TEXT NOT NULL,
                        UNIQUE(folder_id, rel_path)
                    );
                    CREATE TABLE doc_chunks (
                        id TEXT PRIMARY KEY,
                        file_id TEXT NOT NULL REFERENCES doc_files(id) ON DELETE CASCADE,
                        folder_id TEXT NOT NULL REFERENCES doc_folders(id) ON DELETE CASCADE,
                        chunk_index INTEGER NOT NULL,
                        token_count INTEGER NOT NULL,
                        text TEXT NOT NULL,
                        injection_suspicious INTEGER NOT NULL DEFAULT 0,
                        untrusted_content INTEGER NOT NULL DEFAULT 1
                    );
                    CREATE VIRTUAL TABLE doc_chunks_fts USING fts5(
                        chunk_id UNINDEXED,
                        title,
                        text
                    );
                    PRAGMA user_version = 1;
                    """
                )

    def _expire(self) -> None:
        now = self._clock()
        self._pending = {k: v for k, v in self._pending.items() if v["expires"] > now}

    def status(self) -> dict:
        with self._lock:
            self._expire()
            with self._connection() as conn:
                folders = [
                    {
                        "id": row["id"],
                        "path": row["path"],
                        "recursive": bool(row["recursive"]),
                        "added_at": row["added_at"],
                        "last_indexed_at": row["last_indexed_at"],
                        "files": conn.execute(
                            "SELECT COUNT(*) FROM doc_files WHERE folder_id = ?", (row["id"],)
                        ).fetchone()[0],
                        "chunks": conn.execute(
                            "SELECT COUNT(*) FROM doc_chunks WHERE folder_id = ?", (row["id"],)
                        ).fetchone()[0],
                    }
                    for row in conn.execute(
                        "SELECT id, path, recursive, added_at, last_indexed_at "
                        "FROM doc_folders ORDER BY added_at"
                    ).fetchall()
                ]
                total_files = conn.execute("SELECT COUNT(*) FROM doc_files").fetchone()[0]
                total_chunks = conn.execute("SELECT COUNT(*) FROM doc_chunks").fetchone()[0]
            return {
                "folders": folders,
                "total_files": total_files,
                "total_chunks": total_chunks,
                "skipped_last": dict(self._last_skipped),
                "pending": len(self._pending),
            }

    @staticmethod
    def _validate_folder_path(raw_path: object) -> Path:
        if not isinstance(raw_path, str) or not raw_path.strip() or len(raw_path) > 500:
            raise DocumentIndexError("Informe o caminho absoluto de uma pasta local.")
        path = Path(raw_path.strip())
        if not path.is_absolute() or path.is_symlink() or not path.is_dir():
            raise DocumentIndexError("Pasta inexistente, relativa ou link simbólico.")
        resolved = path.resolve()
        if resolved == Path(resolved.anchor) or resolved.name in _SKIP_DIRS:
            raise DocumentIndexError("Pasta não elegível para indexação direta.")
        return resolved

    def prepare(self, action: str, parameters: dict) -> dict:
        if not isinstance(parameters, dict):
            raise DocumentIndexError("Parâmetros inválidos para documentos.")
        action_name = action or str(parameters.get("action") or "add_folder")
        with self._lock:
            self._expire()
            if len(self._pending) >= MAX_PENDING:
                raise DocumentIndexError("Confirme ou descarte as revisões abertas antes.")
            if action_name == "add_folder":
                folder = self._validate_folder_path(parameters.get("path"))
                recursive = bool(parameters.get("recursive", True))
                with self._connection() as conn:
                    count = conn.execute("SELECT COUNT(*) FROM doc_folders").fetchone()[0]
                    exists = conn.execute(
                        "SELECT 1 FROM doc_folders WHERE path = ?", (str(folder),)
                    ).fetchone()
                if exists is not None:
                    raise DocumentIndexError("Esta pasta já está cadastrada; use reindexar.")
                if count >= MAX_FOLDERS:
                    raise DocumentIndexError("Limite máximo de 20 pastas atingido.")
                eligible, skipped = _scan_folder(folder, recursive=recursive)
                payload = {"action": "add_folder", "path": str(folder), "recursive": recursive}
                preview = {
                    "action": "add_folder",
                    "path": str(folder),
                    "recursive": recursive,
                    "eligible_files": len(eligible),
                    "skipped": skipped,
                    "effect": (
                        f"Indexar até {len(eligible)} arquivo(s) de {folder} em trechos locais "
                        "de ~512 tokens; segredos e binários são pulados."
                    ),
                }
            elif action_name == "reindex":
                folder_id = parameters.get("folder_id")
                with self._connection() as conn:
                    if folder_id:
                        rows = conn.execute(
                            "SELECT id, path, recursive FROM doc_folders WHERE id = ?",
                            (str(folder_id),),
                        ).fetchall()
                        if not rows:
                            raise DocumentIndexError("Pasta informada não encontrada no índice.")
                    else:
                        rows = conn.execute(
                            "SELECT id, path, recursive FROM doc_folders"
                        ).fetchall()
                if not rows:
                    raise DocumentIndexError("Nenhuma pasta cadastrada para reindexar.")
                payload = {
                    "action": "reindex",
                    "folder_ids": [row["id"] for row in rows],
                }
                preview = {
                    "action": "reindex",
                    "folders": [row["path"] for row in rows],
                    "effect": (
                        f"Reindexar por hash SHA-256 em {len(rows)} pasta(s): arquivos iguais "
                        "são pulados e removidos saem do índice."
                    ),
                }
            elif action_name == "remove_folder":
                folder_id = str(parameters.get("folder_id") or "")
                with self._connection() as conn:
                    row = conn.execute(
                        "SELECT id, path FROM doc_folders WHERE id = ?", (folder_id,)
                    ).fetchone()
                    if row is None:
                        raise DocumentIndexError("Pasta não encontrada no índice.")
                    chunks = conn.execute(
                        "SELECT COUNT(*) FROM doc_chunks WHERE folder_id = ?", (folder_id,)
                    ).fetchone()[0]
                payload = {"action": "remove_folder", "folder_id": folder_id, "path": row["path"]}
                preview = {
                    "action": "remove_folder",
                    "folder_id": folder_id,
                    "path": row["path"],
                    "chunks_to_remove": chunks,
                    "effect": (
                        f"Remover {row['path']} e apagar {chunks} trecho(s) do índice local "
                        "(arquivos originais no disco não são tocados)."
                    ),
                }
            else:
                raise DocumentIndexError("Ação de documentos inválida.")

            request_id = secrets.token_hex(16)
            digest_hex = hashlib.sha256(
                f"{request_id}:{repr(sorted(payload.items()))}".encode("utf-8")
            ).hexdigest()
            self._pending[request_id] = {
                "payload": payload,
                "hash": digest_hex,
                "preview": preview,
                "expires": self._clock() + REVIEW_TTL_S,
            }
            return {
                "request_id": request_id,
                "payload_hash": digest_hex,
                "preview": preview,
                "expires_in": REVIEW_TTL_S,
            }

    def _entry(self, parameters: dict) -> dict:
        self._expire()
        entry = self._pending.get(parameters.get("request_id"))
        if entry is None or entry["hash"] != parameters.get("payload_hash"):
            raise DocumentIndexError("Revisão de documentos ausente, expirada ou alterada.")
        return entry

    def summary(self, parameters: dict) -> str:
        with self._lock:
            return str(self._entry(parameters)["preview"]["effect"])

    def action(self, parameters: dict) -> str:
        with self._lock:
            return str(self._entry(parameters)["payload"]["action"])

    def discard(self, parameters: dict | None = None) -> dict:
        with self._lock:
            self._expire()
            if isinstance(parameters, dict) and parameters.get("request_id"):
                self._pending.pop(parameters.get("request_id"), None)
            else:
                self._pending.clear()
        return {"message": "Revisões do índice de documentos descartadas."}

    def reset(self) -> None:
        with self._lock:
            self._pending.clear()

    def _index_folder_tx(
        self,
        conn: sqlite3.Connection,
        folder_id: str,
        folder_path: Path,
        recursive: bool,
    ) -> dict[str, int]:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        eligible, skipped = _scan_folder(folder_path, recursive=recursive)
        existing_rows = {
            row["rel_path"]: {"id": row["id"], "sha256": row["sha256"]}
            for row in conn.execute(
                "SELECT id, rel_path, sha256 FROM doc_files WHERE folder_id = ?",
                (folder_id,),
            ).fetchall()
        }
        seen_rels: set[str] = set()
        added = updated = unchanged = chunks_written = 0

        for file_path in eligible:
            rel = file_path.relative_to(folder_path).as_posix()
            seen_rels.add(rel)
            try:
                sha256_hex, extracted = _extract_file_text(file_path)
            except DocumentIndexError:
                skipped["binary"] = skipped.get("binary", 0) + 1
                continue
            prev = existing_rows.get(rel)
            if prev is not None and prev["sha256"] == sha256_hex:
                unchanged += 1
                continue

            if prev is not None:
                file_id = prev["id"]
                conn.execute(
                    "DELETE FROM doc_chunks_fts WHERE chunk_id IN "
                    "(SELECT id FROM doc_chunks WHERE file_id = ?)",
                    (file_id,),
                )
                conn.execute("DELETE FROM doc_chunks WHERE file_id = ?", (file_id,))
                updated += 1
            else:
                file_id = hashlib.sha256(f"{folder_id}:{rel}".encode("utf-8")).hexdigest()[:24]
                added += 1

            raw_chunks = _chunk_tokens(extracted)
            size_bytes = file_path.stat().st_size
            conn.execute(
                """
                INSERT INTO doc_files(
                    id, folder_id, rel_path, abs_path, sha256, ext,
                    size_bytes, chunk_count, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    sha256=excluded.sha256,
                    size_bytes=excluded.size_bytes,
                    chunk_count=excluded.chunk_count,
                    updated_at=excluded.updated_at
                """,
                (
                    file_id,
                    folder_id,
                    rel,
                    str(file_path),
                    sha256_hex,
                    file_path.suffix.lower(),
                    size_bytes,
                    len(raw_chunks),
                    now,
                ),
            )
            for idx, tok_count, chunk_text in raw_chunks:
                masked_chunk, _ = mask_secrets(chunk_text, include_pii=False)
                inj = inspect_untrusted_text(masked_chunk, source="document")
                chunk_id = hashlib.sha256(f"{file_id}:{idx}".encode("utf-8")).hexdigest()[:28]
                conn.execute(
                    """
                    INSERT INTO doc_chunks(
                        id, file_id, folder_id, chunk_index, token_count,
                        text, injection_suspicious, untrusted_content
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                    """,
                    (
                        chunk_id,
                        file_id,
                        folder_id,
                        idx,
                        tok_count,
                        masked_chunk,
                        1 if inj["suspicious"] else 0,
                    ),
                )
                conn.execute(
                    "INSERT INTO doc_chunks_fts(chunk_id, title, text) VALUES (?, ?, ?)",
                    (chunk_id, rel, masked_chunk),
                )
                chunks_written += 1

        removed = 0
        for rel, old in existing_rows.items():
            if rel not in seen_rels:
                conn.execute(
                    "DELETE FROM doc_chunks_fts WHERE chunk_id IN "
                    "(SELECT id FROM doc_chunks WHERE file_id = ?)",
                    (old["id"],),
                )
                conn.execute("DELETE FROM doc_chunks WHERE file_id = ?", (old["id"],))
                conn.execute("DELETE FROM doc_files WHERE id = ?", (old["id"],))
                removed += 1

        conn.execute(
            "UPDATE doc_folders SET last_indexed_at = ? WHERE id = ?",
            (now, folder_id),
        )
        self._last_skipped = skipped
        return {
            "added": added,
            "updated": updated,
            "unchanged": unchanged,
            "removed": removed,
            "chunks_written": chunks_written,
        }

    def get_chunks(self, chunk_ids: list[str]) -> list[dict]:
        if not chunk_ids:
            return []
        placeholders = ",".join("?" for _ in chunk_ids)
        with self._connection() as conn:
            rows = conn.execute(
                f"""
                SELECT c.id, c.file_id, c.folder_id, c.chunk_index, c.token_count,
                       c.text, c.injection_suspicious, f.rel_path, f.abs_path
                FROM doc_chunks c
                JOIN doc_files f ON f.id = c.file_id
                WHERE c.id IN ({placeholders})
                """,
                tuple(chunk_ids),
            ).fetchall()
        by_id = {
            row["id"]: {
                "chunk_id": row["id"],
                "file_id": row["file_id"],
                "folder_id": row["folder_id"],
                "chunk_index": row["chunk_index"],
                "token_count": row["token_count"],
                "title": row["rel_path"],
                "path": row["abs_path"],
                "text": row["text"],
                "injection_suspicious": bool(row["injection_suspicious"]),
                "untrusted_content": True,
            }
            for row in rows
        }
        return [by_id[cid] for cid in chunk_ids if cid in by_id]

    def __call__(self, proposal) -> ExecutionReceipt:
        if proposal.capability != "documents":
            return ExecutionReceipt(
                EffectState.FAILED,
                "Capacidade de documentos inválida.",
                {"execution_skipped": True},
            )
        with self._lock:
            self._expire()
            entry = self._pending.pop(proposal.parameters.get("request_id"), None)
            if entry is None or entry["hash"] != proposal.parameters.get("payload_hash"):
                return ExecutionReceipt(
                    EffectState.FAILED,
                    "Revisão de documentos ausente, expirada ou alterada.",
                    {"execution_skipped": True},
                )
            payload = entry["payload"]
            action_name = payload["action"]
            try:
                with self._connection() as conn, conn:
                    if action_name == "add_folder":
                        folder = self._validate_folder_path(payload["path"])
                        folder_id = hashlib.sha256(str(folder).encode("utf-8")).hexdigest()[:16]
                        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
                        conn.execute(
                            "INSERT INTO doc_folders(id, path, recursive, added_at, "
                            "last_indexed_at) VALUES (?, ?, ?, ?, ?)",
                            (folder_id, str(folder), 1 if payload["recursive"] else 0, now, now),
                        )
                        stats = self._index_folder_tx(
                            conn, folder_id, folder, bool(payload["recursive"])
                        )
                        return ExecutionReceipt(
                            EffectState.CONFIRMED,
                            (
                                f"Pasta indexada ({stats['added']} arquivo(s), "
                                f"{stats['chunks_written']} trecho(s))."
                            ),
                            {"state_verified": True, "folder_id": folder_id, **stats},
                        )
                    if action_name == "reindex":
                        totals = {
                            "added": 0,
                            "updated": 0,
                            "unchanged": 0,
                            "removed": 0,
                            "chunks_written": 0,
                        }
                        for fid in payload["folder_ids"]:
                            row = conn.execute(
                                "SELECT id, path, recursive FROM doc_folders WHERE id = ?", (fid,)
                            ).fetchone()
                            if row is None:
                                continue
                            fpath = Path(row["path"])
                            if not fpath.is_dir():
                                raise DocumentIndexError("Pasta cadastrada não existe mais.")
                            part = self._index_folder_tx(conn, fid, fpath, bool(row["recursive"]))
                            for k in totals:
                                totals[k] += part[k]
                        return ExecutionReceipt(
                            EffectState.CONFIRMED,
                            (
                                f"Reindexação concluída: +{totals['added']} novo(s), "
                                f"{totals['updated']} atualizado(s), "
                                f"{totals['unchanged']} inalterado(s), "
                                f"-{totals['removed']} removido(s)."
                            ),
                            {"state_verified": True, **totals},
                        )
                    if action_name == "remove_folder":
                        fid = payload["folder_id"]
                        conn.execute(
                            "DELETE FROM doc_chunks_fts WHERE chunk_id IN "
                            "(SELECT id FROM doc_chunks WHERE folder_id = ?)",
                            (fid,),
                        )
                        conn.execute("DELETE FROM doc_chunks WHERE folder_id = ?", (fid,))
                        conn.execute("DELETE FROM doc_files WHERE folder_id = ?", (fid,))
                        cur = conn.execute("DELETE FROM doc_folders WHERE id = ?", (fid,))
                        if cur.rowcount != 1:
                            raise DocumentIndexError("Pasta já removida do índice.")
                        return ExecutionReceipt(
                            EffectState.CONFIRMED,
                            "Pasta e trechos removidos do índice local.",
                            {"state_verified": True, "folder_id": fid},
                        )
                    raise DocumentIndexError("Ação de documentos desconhecida.")
            except (DocumentIndexError, OSError, sqlite3.Error, ValueError) as exc:
                return ExecutionReceipt(
                    EffectState.FAILED,
                    str(exc)[:300],
                    {"execution_skipped": False},
                )
