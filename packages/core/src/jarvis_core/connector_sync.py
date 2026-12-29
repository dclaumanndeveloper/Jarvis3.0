"""Motor local de sincronização incremental para conectores externos (Fase 19.1).

- Persiste conectores somente leitura, checkpoints, itens deduplicados por
  ``(connector_id, external_id)`` + ``content_hash``, anexos limitados e índice FTS5 em
  ``connectors.sqlite3`` no workspace do projeto (incluído em ``LocalBackupService``).
- Commit atômico por página: uma queda no meio preserva os checkpoints concluídos e retoma do
  ponto salvo sem duplicar registros.
- Credenciais e segredos nunca são aceitos aqui; todo texto externo sai marcado como
  ``untrusted_content: True``, mascarado por ``secret_scanner`` e sinalizado por
  ``prompt_injection``.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Callable, Iterator

from .hybrid_search import sanitize_fts_query
from .prompt_injection import inspect_untrusted_text
from .receipts import EffectState, ExecutionReceipt
from .secret_scanner import mask_secrets

DB_FILE = "connectors.sqlite3"
SCHEMA_VERSION = 1
MAX_CONNECTORS = 30
MAX_ITEMS_PER_SYNC = 500
MAX_ATTACHMENTS_PER_ITEM = 5
MAX_ATTACHMENT_BYTES = 2 * 1024 * 1024
MAX_TEXT_CHARS = 24_000
MAX_PENDING = 4
REVIEW_TTL_S = 300.0

_FORBIDDEN_CREDENTIAL_KEYS = frozenset(
    {
        "token",
        "access_token",
        "refresh_token",
        "password",
        "app_password",
        "secret",
        "client_secret",
        "api_key",
    }
)
_BLOCKED_ATTACHMENT_RE = re.compile(
    r"(?:\.env(?:\.|$)|\.pem$|\.key$|\.p12$|\.pfx$|\.exe$|\.dll$|\.bat$|\.ps1$|"
    r"secret|credential|password)",
    re.I,
)
_ALLOWED_KINDS = frozenset(
    {
        "gmail",
        "imap",
        "outlook_mail",
        "google_drive",
        "google_contacts",
        "google_tasks",
        "obsidian",
        "notion",
        "apple_notes",
        "granola",
        "dropbox",
        "github_notifications",
        "feeds",
        "spotify",
        "apple_music",
        "oura",
        "strava",
        "other",
    }
)


class ConnectorSyncError(ValueError):
    """Erro de validação, sincronização ou armazenamento de conectores."""


class ConnectorSyncEngine:
    """Capacidade revisada ``connectors`` + banco FTS5 ``connectors.sqlite3``."""

    def __init__(self, workspace: Path, *, clock=time.monotonic) -> None:
        self.workspace = Path(workspace)
        if not self.workspace.is_absolute():
            raise ConnectorSyncError("Workspace de conectores deve usar caminho absoluto.")
        self.db_path = self.workspace / DB_FILE
        self._clock = clock
        self._lock = RLock()
        self._pending: dict[str, dict] = {}
        self.workspace.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        if self.db_path.is_symlink():
            raise ConnectorSyncError("Banco de conectores inválido (link simbólico).")
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            yield conn
        except sqlite3.Error as exc:
            raise ConnectorSyncError(f"Erro no banco de conectores: {str(exc)[:180]}") from exc
        finally:
            if conn is not None:
                conn.close()

    def _init_db(self) -> None:
        with self._connection() as conn, conn:
            ver = conn.execute("PRAGMA user_version").fetchone()[0]
            if ver > SCHEMA_VERSION:
                raise ConnectorSyncError(
                    "Banco de conectores criado por versão mais nova do Jarvis."
                )
            if ver == 0:
                conn.executescript(
                    """
                    CREATE TABLE connectors (
                        id TEXT PRIMARY KEY,
                        kind TEXT NOT NULL,
                        account_label TEXT NOT NULL,
                        read_only INTEGER NOT NULL DEFAULT 1,
                        checkpoint_cursor TEXT NOT NULL DEFAULT '',
                        total_items INTEGER NOT NULL DEFAULT 0,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE connector_items (
                        id TEXT PRIMARY KEY,
                        connector_id TEXT NOT NULL,
                        external_id TEXT NOT NULL,
                        title TEXT NOT NULL,
                        body_text TEXT NOT NULL,
                        author TEXT NOT NULL,
                        source_url TEXT NOT NULL,
                        content_hash TEXT NOT NULL,
                        item_timestamp TEXT NOT NULL,
                        injection_suspicious INTEGER NOT NULL DEFAULT 0,
                        untrusted_content INTEGER NOT NULL DEFAULT 1,
                        synced_at TEXT NOT NULL,
                        UNIQUE(connector_id, external_id)
                    );
                    CREATE INDEX connector_items_conn_idx
                        ON connector_items(connector_id, item_timestamp);
                    CREATE TABLE connector_attachments (
                        id TEXT PRIMARY KEY,
                        item_id TEXT NOT NULL,
                        connector_id TEXT NOT NULL,
                        filename TEXT NOT NULL,
                        mime_type TEXT NOT NULL,
                        size_bytes INTEGER NOT NULL,
                        content_hash TEXT NOT NULL,
                        text_excerpt TEXT NOT NULL
                    );
                    CREATE INDEX connector_att_item_idx
                        ON connector_attachments(item_id);
                    CREATE VIRTUAL TABLE connector_items_fts USING fts5(
                        item_id UNINDEXED,
                        connector_id UNINDEXED,
                        title,
                        body_text,
                        tokenize='unicode61'
                    );
                    PRAGMA user_version = 1;
                    """
                )

    def _expire(self) -> None:
        now = self._clock()
        self._pending = {k: v for k, v in self._pending.items() if v["expires"] > now}

    def discard(self) -> None:
        with self._lock:
            self._pending.clear()

    def reset(self) -> None:
        self.discard()

    def status(self) -> dict:
        with self._lock:
            self._expire()
            with self._connection() as conn:
                rows = conn.execute(
                    """
                    SELECT id, kind, account_label, read_only, checkpoint_cursor,
                           total_items, updated_at
                    FROM connectors
                    ORDER BY kind ASC, account_label ASC, id ASC
                    """
                ).fetchall()
                att_count = conn.execute("SELECT COUNT(*) FROM connector_attachments").fetchone()[0]
                item_count = conn.execute("SELECT COUNT(*) FROM connector_items").fetchone()[0]
            return {
                "available": True,
                "read_only_default": True,
                "connectors": [
                    {
                        "id": row["id"],
                        "kind": row["kind"],
                        "account_label": row["account_label"],
                        "read_only": bool(row["read_only"]),
                        "checkpoint_cursor": row["checkpoint_cursor"],
                        "total_items": row["total_items"],
                        "updated_at": row["updated_at"],
                    }
                    for row in rows
                ],
                "total_items": item_count,
                "total_attachments": att_count,
                "pending_reviews": len(self._pending),
            }

    def ensure_registered(self, kind: str, account_label: str) -> dict:
        """Cadastra o conector se ainda não existir; usado após conexão ao vivo confirmada."""
        kind = str(kind or "").strip().casefold()
        label = str(account_label or "").strip()
        if kind not in _ALLOWED_KINDS:
            raise ConnectorSyncError("Tipo de conector não suportado.")
        if not label or len(label) > 120:
            raise ConnectorSyncError("Informe account_label entre 1 e 120 caracteres.")
        connector_id = hashlib.sha256(
            f"{kind}:{label.casefold()}".encode("utf-8")
        ).hexdigest()[:16]
        existing = self.get_connector(connector_id)
        if existing is not None:
            return existing
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock:
            with self._connection() as conn:
                count = conn.execute("SELECT COUNT(*) FROM connectors").fetchone()[0]
                if count >= MAX_CONNECTORS:
                    raise ConnectorSyncError("Limite máximo de 30 conectores atingido.")
            with self._connection() as conn, conn:
                conn.execute(
                    """
                    INSERT INTO connectors(
                        id, kind, account_label, read_only,
                        checkpoint_cursor, total_items, updated_at
                    ) VALUES (?, ?, ?, 1, '', 0, ?)
                    """,
                    (connector_id, kind, label, now),
                )
        row = self.get_connector(connector_id)
        if row is None:
            raise ConnectorSyncError("Conector não gravado.")
        return row

    def get_connector(self, connector_id: str) -> dict | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT id, kind, account_label, read_only, checkpoint_cursor, "
                "total_items, updated_at FROM connectors WHERE id = ?",
                (str(connector_id),),
            ).fetchone()
        if row is None:
            return None
        return dict(row)

    def sync_pages(
        self,
        connector_id: str,
        page_fetcher: Callable[[str], dict],
        *,
        max_pages: int = 20,
        max_items: int = MAX_ITEMS_PER_SYNC,
    ) -> dict:
        """Sincroniza páginas incrementalmente gravando checkpoint atômico por página."""
        if not callable(page_fetcher):
            raise ConnectorSyncError("Fornecedor de páginas inválido.")
        if (
            isinstance(max_pages, bool)
            or not isinstance(max_pages, int)
            or not 1 <= max_pages <= 100
        ):
            raise ConnectorSyncError("max_pages deve ficar entre 1 e 100.")
        if (
            isinstance(max_items, bool)
            or not isinstance(max_items, int)
            or not 1 <= max_items <= MAX_ITEMS_PER_SYNC
        ):
            raise ConnectorSyncError(f"max_items deve ficar entre 1 e {MAX_ITEMS_PER_SYNC}.")

        with self._lock:
            row = self.get_connector(connector_id)
            if row is None:
                raise ConnectorSyncError("Conector não encontrado.")
            cursor = str(row["checkpoint_cursor"] or "")
            stats = {
                "connector_id": connector_id,
                "pages_processed": 0,
                "added": 0,
                "updated": 0,
                "unchanged": 0,
                "attachments_saved": 0,
                "attachments_skipped": 0,
                "checkpoint_cursor": cursor,
            }
            processed_total = 0

            for _ in range(max_pages):
                if processed_total >= max_items:
                    break
                page = page_fetcher(cursor)
                if not isinstance(page, dict):
                    raise ConnectorSyncError("Resposta de página de sincronização inválida.")
                items = page.get("items") or []
                if not isinstance(items, list):
                    raise ConnectorSyncError("Lista de itens da página inválida.")
                raw_next = page.get("next_cursor")
                next_cursor = str(raw_next if raw_next is not None else cursor)
                has_more = bool(page.get("has_more", False))

                remaining = max_items - processed_total
                batch = items[:remaining]
                now = datetime.now(timezone.utc).isoformat(timespec="seconds")

                with self._connection() as conn, conn:
                    for raw_item in batch:
                        if not isinstance(raw_item, dict):
                            continue
                        ext_id = str(raw_item.get("external_id") or "").strip()[:160]
                        if not ext_id:
                            continue
                        raw_title = str(raw_item.get("title") or "")[:500]
                        raw_body = str(raw_item.get("body_text") or "")[:MAX_TEXT_CHARS]
                        author = str(raw_item.get("author") or "")[:200]
                        source_url = str(raw_item.get("source_url") or "")[:500]
                        item_ts = str(raw_item.get("item_timestamp") or now)[:64]

                        masked_title, _ = mask_secrets(raw_title, include_pii=False)
                        masked_body, _ = mask_secrets(raw_body, include_pii=False)
                        inj = inspect_untrusted_text(
                            f"{masked_title}\n{masked_body}", source="connector_item"
                        )
                        is_inj = bool(inj["suspicious"] or raw_item.get("injection_suspicious"))
                        inj_flag = 1 if is_inj else 0

                        raw_attachments = raw_item.get("attachments") or []
                        att_records: list[tuple[str, str, int, str, str]] = []
                        for att in raw_attachments[:MAX_ATTACHMENTS_PER_ITEM]:
                            if not isinstance(att, dict):
                                stats["attachments_skipped"] += 1
                                continue
                            fname = Path(str(att.get("filename") or "")).name[:180]
                            mime = str(att.get("mime_type") or "application/octet-stream")[:120]
                            size = int(att.get("size_bytes") or 0)
                            if (
                                not fname
                                or _BLOCKED_ATTACHMENT_RE.search(fname)
                                or size < 0
                                or size > MAX_ATTACHMENT_BYTES
                            ):
                                stats["attachments_skipped"] += 1
                                continue
                            raw_excerpt = str(att.get("text_excerpt") or "")[:4000]
                            masked_att, _ = mask_secrets(raw_excerpt, include_pii=False)
                            att_hash = hashlib.sha256(
                                f"{fname}:{size}:{masked_att}".encode("utf-8")
                            ).hexdigest()[:32]
                            att_records.append((fname, mime, size, att_hash, masked_att))

                        content_hash = hashlib.sha256(
                            f"{masked_title}\n{masked_body}\n{len(att_records)}".encode("utf-8")
                        ).hexdigest()[:32]
                        item_id = hashlib.sha256(
                            f"{connector_id}:{ext_id}".encode("utf-8")
                        ).hexdigest()[:24]

                        prev = conn.execute(
                            "SELECT content_hash FROM connector_items WHERE id = ?",
                            (item_id,),
                        ).fetchone()
                        if prev is not None and prev["content_hash"] == content_hash:
                            stats["unchanged"] += 1
                            processed_total += 1
                            continue

                        if prev is not None:
                            conn.execute(
                                "DELETE FROM connector_attachments WHERE item_id = ?", (item_id,)
                            )
                            conn.execute(
                                "DELETE FROM connector_items_fts WHERE item_id = ?", (item_id,)
                            )
                            stats["updated"] += 1
                        else:
                            stats["added"] += 1

                        conn.execute(
                            """
                            INSERT INTO connector_items(
                                id, connector_id, external_id, title, body_text, author,
                                source_url, content_hash, item_timestamp,
                                injection_suspicious, untrusted_content, synced_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                            ON CONFLICT(id) DO UPDATE SET
                                title=excluded.title,
                                body_text=excluded.body_text,
                                author=excluded.author,
                                source_url=excluded.source_url,
                                content_hash=excluded.content_hash,
                                item_timestamp=excluded.item_timestamp,
                                injection_suspicious=excluded.injection_suspicious,
                                synced_at=excluded.synced_at
                            """,
                            (
                                item_id,
                                connector_id,
                                ext_id,
                                masked_title,
                                masked_body,
                                author,
                                source_url,
                                content_hash,
                                item_ts,
                                inj_flag,
                                now,
                            ),
                        )
                        conn.execute(
                            "INSERT INTO connector_items_fts("
                            "item_id, connector_id, title, body_text) VALUES (?, ?, ?, ?)",
                            (item_id, connector_id, masked_title, masked_body),
                        )
                        for idx_att, (fname, mime, size, att_hash, masked_att) in enumerate(
                            att_records
                        ):
                            att_id = hashlib.sha256(
                                f"{item_id}:{idx_att}:{fname}".encode("utf-8")
                            ).hexdigest()[:24]
                            conn.execute(
                                """
                                INSERT INTO connector_attachments(
                                    id, item_id, connector_id, filename, mime_type,
                                    size_bytes, content_hash, text_excerpt
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    att_id,
                                    item_id,
                                    connector_id,
                                    fname,
                                    mime,
                                    size,
                                    att_hash,
                                    masked_att,
                                ),
                            )
                            stats["attachments_saved"] += 1
                        processed_total += 1

                    total_for_conn = conn.execute(
                        "SELECT COUNT(*) FROM connector_items WHERE connector_id = ?",
                        (connector_id,),
                    ).fetchone()[0]
                    conn.execute(
                        "UPDATE connectors SET checkpoint_cursor = ?, total_items = ?, "
                        "updated_at = ? WHERE id = ?",
                        (next_cursor, total_for_conn, now, connector_id),
                    )

                stats["pages_processed"] += 1
                cursor = next_cursor
                stats["checkpoint_cursor"] = cursor
                if not has_more:
                    break

            return stats

    def search(
        self,
        query: str,
        *,
        connector_id: str | None = None,
        limit: int = 20,
    ) -> list[dict]:
        """Busca itens sincronizados via SQLite FTS5 ``bm25()``."""
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ConnectorSyncError("Limite de busca deve ficar entre 1 e 100.")
        fts_expr = sanitize_fts_query(query)
        sql = """
            SELECT i.id, i.connector_id, i.external_id, i.title, i.body_text, i.author,
                   i.source_url, i.item_timestamp, i.injection_suspicious,
                   bm25(connector_items_fts) AS bm25_raw
            FROM connector_items_fts
            JOIN connector_items i ON i.id = connector_items_fts.item_id
            WHERE connector_items_fts MATCH ?
        """
        params: list[object] = [fts_expr]
        if connector_id:
            sql += " AND i.connector_id = ?"
            params.append(str(connector_id))
        sql += " ORDER BY bm25_raw ASC, i.id ASC LIMIT ?"
        params.append(limit)
        with self._connection() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [
            {
                "item_id": row["id"],
                "connector_id": row["connector_id"],
                "external_id": row["external_id"],
                "title": row["title"],
                "body_text": row["body_text"],
                "author": row["author"],
                "source_url": row["source_url"],
                "item_timestamp": row["item_timestamp"],
                "bm25_score": float(-row["bm25_raw"]),
                "injection_suspicious": bool(row["injection_suspicious"]),
                "untrusted_content": True,
            }
            for row in rows
        ]

    def list_items(self, connector_id: str, *, limit: int = 50) -> list[dict]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
            raise ConnectorSyncError("Limite de itens deve ficar entre 1 e 200.")
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT id, connector_id, external_id, title, body_text, author,
                       source_url, item_timestamp, injection_suspicious, synced_at
                FROM connector_items
                WHERE connector_id = ?
                ORDER BY item_timestamp DESC, id ASC
                LIMIT ?
                """,
                (str(connector_id), limit),
            ).fetchall()
        return [
            {
                "item_id": row["id"],
                "connector_id": row["connector_id"],
                "external_id": row["external_id"],
                "title": row["title"],
                "body_text": row["body_text"],
                "author": row["author"],
                "source_url": row["source_url"],
                "item_timestamp": row["item_timestamp"],
                "injection_suspicious": bool(row["injection_suspicious"]),
                "untrusted_content": True,
                "synced_at": row["synced_at"],
            }
            for row in rows
        ]

    def prepare(self, action: str | None = None, parameters: dict | None = None) -> dict:
        if not isinstance(parameters, dict):
            raise ConnectorSyncError("Parâmetros inválidos para conectores.")
        lowered_keys = {str(k).casefold() for k in parameters}
        if lowered_keys & _FORBIDDEN_CREDENTIAL_KEYS:
            raise ConnectorSyncError(
                "Credenciais não são armazenadas no conector; "
                "use exclusivamente o cofre do sistema."
            )
        action_name = action or str(parameters.get("action") or "register")

        with self._lock:
            self._expire()
            if len(self._pending) >= MAX_PENDING:
                raise ConnectorSyncError("Confirme ou descarte revisões de conectores anteriores.")

            if action_name == "register":
                kind = str(parameters.get("kind") or "").strip().casefold()
                label = str(parameters.get("account_label") or "").strip()
                if kind not in _ALLOWED_KINDS:
                    raise ConnectorSyncError("Tipo de conector não suportado.")
                if not label or len(label) > 120:
                    raise ConnectorSyncError("Informe account_label entre 1 e 120 caracteres.")
                connector_id = hashlib.sha256(
                    f"{kind}:{label.casefold()}".encode("utf-8")
                ).hexdigest()[:16]
                with self._connection() as conn:
                    count = conn.execute("SELECT COUNT(*) FROM connectors").fetchone()[0]
                    exists = conn.execute(
                        "SELECT 1 FROM connectors WHERE id = ?", (connector_id,)
                    ).fetchone()
                if exists is not None:
                    raise ConnectorSyncError("Este conector já está cadastrado.")
                if count >= MAX_CONNECTORS:
                    raise ConnectorSyncError("Limite máximo de 30 conectores atingido.")
                payload = {
                    "action": "register",
                    "connector_id": connector_id,
                    "kind": kind,
                    "account_label": label,
                }
                preview = {
                    "action": "register",
                    "connector_id": connector_id,
                    "kind": kind,
                    "account_label": label,
                    "read_only": True,
                    "effect": (
                        f"Cadastrar conector somente leitura {kind} ({label}); "
                        "nenhuma credencial é salva em disco ou backup."
                    ),
                }
            elif action_name == "remove":
                connector_id = str(parameters.get("connector_id") or "").strip()
                with self._connection() as conn:
                    row = conn.execute(
                        "SELECT id, kind, account_label, total_items FROM connectors WHERE id = ?",
                        (connector_id,),
                    ).fetchone()
                    if row is None:
                        raise ConnectorSyncError("Conector não encontrado.")
                payload = {
                    "action": "remove",
                    "connector_id": connector_id,
                    "kind": row["kind"],
                    "account_label": row["account_label"],
                }
                preview = {
                    "action": "remove",
                    "connector_id": connector_id,
                    "items_to_remove": row["total_items"],
                    "effect": (
                        f"Remover conector {row['kind']} ({row['account_label']}) e apagar "
                        f"{row['total_items']} item(ns) sincronizado(s) apenas da cópia local."
                    ),
                }
            else:
                raise ConnectorSyncError("Ação de conectores inválida.")

            request_id = secrets.token_hex(16)
            digest_hex = hashlib.sha256(
                f"{request_id}:{sorted(payload.items())!r}".encode("utf-8")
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
                "expires_in": int(REVIEW_TTL_S),
            }

    def summary(self, parameters: dict) -> str:
        with self._lock:
            self._expire()
            entry = self._pending.get(parameters.get("request_id"))
            if entry is None or entry["hash"] != parameters.get("payload_hash"):
                raise ConnectorSyncError("Revisão de conector expirada ou alterada.")
            return str(entry["preview"]["effect"])

    def action(self, parameters: dict) -> str:
        with self._lock:
            self._expire()
            entry = self._pending.get(parameters.get("request_id"))
            if entry is None or entry["hash"] != parameters.get("payload_hash"):
                raise ConnectorSyncError("Revisão de conector expirada ou alterada.")
            return str(entry["payload"]["action"])

    def __call__(self, proposal) -> ExecutionReceipt:
        if proposal.capability != "connectors":
            return ExecutionReceipt(
                EffectState.FAILED,
                "Capacidade de conectores inválida.",
                {"execution_skipped": True},
            )
        with self._lock:
            self._expire()
            entry = self._pending.pop(proposal.parameters.get("request_id"), None)
            if entry is None or entry["hash"] != proposal.parameters.get("payload_hash"):
                return ExecutionReceipt(
                    EffectState.FAILED,
                    "Revisão de conector ausente, expirada ou alterada.",
                    {"execution_skipped": True},
                )
            payload = entry["payload"]
            action_name = payload["action"]
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            try:
                with self._connection() as conn, conn:
                    if action_name == "register":
                        conn.execute(
                            """
                            INSERT INTO connectors(
                                id, kind, account_label, read_only,
                                checkpoint_cursor, total_items, updated_at
                            ) VALUES (?, ?, ?, 1, '', 0, ?)
                            """,
                            (
                                payload["connector_id"],
                                payload["kind"],
                                payload["account_label"],
                                now,
                            ),
                        )
                        return ExecutionReceipt(
                            EffectState.CONFIRMED,
                            f"Conector somente leitura {payload['kind']} cadastrado.",
                            {
                                "state_verified": True,
                                "connector_id": payload["connector_id"],
                                "read_only": True,
                            },
                        )
                    if action_name == "remove":
                        cid = payload["connector_id"]
                        conn.execute(
                            "DELETE FROM connector_items_fts WHERE connector_id = ?", (cid,)
                        )
                        conn.execute(
                            "DELETE FROM connector_attachments WHERE connector_id = ?", (cid,)
                        )
                        conn.execute(
                            "DELETE FROM connector_items WHERE connector_id = ?", (cid,)
                        )
                        cur = conn.execute("DELETE FROM connectors WHERE id = ?", (cid,))
                        if cur.rowcount != 1:
                            raise ConnectorSyncError("Conector já removido.")
                        return ExecutionReceipt(
                            EffectState.CONFIRMED,
                            "Conector e dados sincronizados removidos da base local.",
                            {"state_verified": True, "connector_id": cid},
                        )
                    raise ConnectorSyncError("Ação de conector desconhecida.")
            except (ConnectorSyncError, OSError, sqlite3.Error, ValueError) as exc:
                return ExecutionReceipt(
                    EffectState.FAILED,
                    str(exc)[:300],
                    {"execution_skipped": False},
                )
