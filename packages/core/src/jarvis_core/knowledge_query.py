"""Consulta SQL somente leitura e varredura semântica local de trechos (Fase 18.7).

- ``run_readonly_sql``: abre banco SQLite em modo ``?mode=ro``, ativa ``PRAGMA query_only = ON``,
  instala ``set_authorizer`` restrito exclusivamente a ``SELECT``, ``READ`` e ``FUNCTION``,
  exige instrução única (sem múltiplos comandos separados por ``;``), impõe teto de linhas
  (``max_rows <= 100``) e passo máximo via ``set_progress_handler``.
- ``semantic_scan_chunks``: varredura local limitada a ``max_chunks <= 20``, recusando sempre
  qualquer perfil cloud e marcando trechos com ``untrusted_content: true`` e sinais de injection.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from urllib.parse import quote

from . import ai_protocol
from .document_index import DocumentIndex
from .hybrid_search import _CLOUD_REFUSAL, HybridSearch
from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets

MAX_SQL_CHARS = 2000
DEFAULT_MAX_ROWS = 50
MAX_ROWS_LIMIT = 100
DEFAULT_MAX_CHUNKS = 20
MAX_CHUNKS_LIMIT = 20
_ALLOWED_AUTH_ACTIONS = frozenset(
    {
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
    }
)


class KnowledgeQueryError(ValueError):
    """Erro de validação, segurança ou execução na consulta de conhecimento."""


def _validate_single_select(sql: object) -> str:
    if not isinstance(sql, str) or not sql.strip():
        raise KnowledgeQueryError("Informe uma consulta SQL SELECT.")
    clean = sql.strip()
    if len(clean) > MAX_SQL_CHARS or "\0" in clean:
        raise KnowledgeQueryError("Consulta SQL excede limite ou contém bytes inválidos.")
    # Remove at most one trailing semicolon, then reject any remaining semicolon/multi-statement.
    if clean.endswith(";"):
        clean = clean[:-1].strip()
    if not clean or ";" in clean:
        raise KnowledgeQueryError("Apenas uma única instrução SQL é permitida.")
    head = clean.lstrip().split(None, 1)[0].casefold()
    if head not in {"select", "with"}:
        raise KnowledgeQueryError("Apenas instruções SELECT/WITH são permitidas.")
    return clean


def _authorizer(action: int, arg1, arg2, db_name, trigger_name) -> int:
    if action in _ALLOWED_AUTH_ACTIONS:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def _cell_value(value):
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")[:500]
    if isinstance(value, str):
        return value[:1000]
    return value


def run_readonly_sql(
    db_path: Path,
    sql: str,
    *,
    max_rows: int = DEFAULT_MAX_ROWS,
    timeout_steps: int = 100_000,
) -> dict:
    """Executa uma consulta ``SELECT`` estritamente somente leitura sobre ``db_path``."""
    target = Path(db_path)
    if not target.is_absolute() or target.is_symlink() or not target.is_file():
        raise KnowledgeQueryError("Banco de conhecimento indisponível ou inválido.")
    if isinstance(max_rows, bool) or not isinstance(max_rows, int):
        raise KnowledgeQueryError("max_rows deve ser um inteiro.")
    if isinstance(timeout_steps, bool) or not isinstance(timeout_steps, int) or timeout_steps < 100:
        raise KnowledgeQueryError("timeout_steps inválido.")

    row_cap = max(1, min(MAX_ROWS_LIMIT, max_rows))
    clean_sql = _validate_single_select(sql)
    uri = f"file:{quote(str(target.resolve()), safe=':/\\')}?mode=ro"

    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")

        steps = [0]

        def _progress() -> int:
            steps[0] += 1000
            return 1 if steps[0] > timeout_steps else 0

        conn.set_progress_handler(_progress, 1000)
        conn.set_authorizer(_authorizer)

        cursor = conn.execute(clean_sql)
        columns = [desc[0] for desc in (cursor.description or ())]
        fetched = cursor.fetchmany(row_cap + 1)
        truncated = len(fetched) > row_cap
        rows = [
            [_cell_value(row[idx]) for idx in range(len(columns))]
            for row in fetched[:row_cap]
        ]
        return {
            "read_only": True,
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "truncated": truncated,
            "max_rows": row_cap,
        }
    except sqlite3.OperationalError as exc:
        msg = str(exc).casefold()
        if "interrupted" in msg:
            raise KnowledgeQueryError("Consulta SQL excedeu o limite de execução.") from exc
        if "not authorized" in msg or "attempt to write a readonly database" in msg:
            raise KnowledgeQueryError("Operação não autorizada em modo somente leitura.") from exc
        raise KnowledgeQueryError(f"Erro na consulta SQL: {str(exc)[:180]}") from exc
    except sqlite3.DatabaseError as exc:
        raise KnowledgeQueryError(f"Consulta SQL recusada: {str(exc)[:180]}") from exc
    finally:
        if conn is not None:
            conn.set_authorizer(None)
            conn.set_progress_handler(None, 0)
            conn.close()


def _check_not_cloud(ai_providers, semantic, profile_id: str | None) -> None:
    if not profile_id:
        return
    if isinstance(profile_id, str) and profile_id.casefold() in set(ai_protocol.CLOUD):
        raise KnowledgeQueryError(_CLOUD_REFUSAL)
    if ai_providers is not None:
        profiles = []
        if hasattr(ai_providers, "list_profiles"):
            try:
                profiles = ai_providers.list_profiles()
            except Exception:
                profiles = []
        elif hasattr(ai_providers, "status"):
            try:
                profiles = ai_providers.status().get("profiles", [])
            except Exception:
                profiles = []
        for item in profiles:
            if isinstance(item, dict) and item.get("id") == profile_id:
                if item.get("provider") in ai_protocol.CLOUD:
                    raise KnowledgeQueryError(_CLOUD_REFUSAL)
    if semantic is not None and hasattr(semantic, "_validated_profiles"):
        for item in semantic._validated_profiles():
            if item.get("id") == profile_id:
                if item.get("provider") in ai_protocol.CLOUD:
                    raise KnowledgeQueryError(_CLOUD_REFUSAL)


def semantic_scan_chunks(
    documents: DocumentIndex,
    query: str,
    *,
    ai_providers=None,
    semantic=None,
    embedder=None,
    profile_id: str | None = None,
    use_dense: bool = False,
    max_chunks: int = DEFAULT_MAX_CHUNKS,
) -> dict:
    """Varredura local limitada de trechos indexados com recusa explícita a perfis cloud."""
    if not isinstance(query, str) or not query.strip() or len(query.strip()) > 500:
        raise KnowledgeQueryError("Informe uma consulta de 1 a 500 caracteres.")
    if isinstance(max_chunks, bool) or not isinstance(max_chunks, int):
        raise KnowledgeQueryError("max_chunks deve ser um inteiro.")
    _check_not_cloud(ai_providers, semantic, profile_id)

    cap = max(1, min(MAX_CHUNKS_LIMIT, max_chunks))
    searcher = HybridSearch(documents, semantic=semantic, embedder=embedder)
    try:
        res = searcher.search(
            query.strip(),
            limit=cap,
            use_dense=use_dense,
            profile_id=profile_id,
        )
    except ValueError as exc:
        raise KnowledgeQueryError(str(exc)) from exc

    scanned: list[dict] = []
    for item in res.get("results", [])[:cap]:
        masked, redacted = mask_secrets(str(item.get("text", "")), include_pii=False)
        inj = inspect_untrusted_text(masked, source="semantic_scan")
        reasons = [s["kind"] for s in inj.get("signals", [])]
        if item.get("injection_suspicious") and not reasons:
            reasons = ["flagged_at_index"]
        scanned.append(
            {
                "chunk_id": item["chunk_id"],
                "title": item["title"],
                "path": item.get("path", ""),
                "score": item.get("rrf_score", item.get("bm25_score", 0.0)),
                "excerpt": masked[:500],
                "redacted_count": len(redacted),
                "injection_suspicious": bool(
                    inj["suspicious"] or item.get("injection_suspicious")
                ),
                "injection_reasons": reasons,
                "untrusted_content": True,
            }
        )

    return {
        "query": query.strip(),
        "mode": res.get("mode", "bm25"),
        "degraded_reason": res.get("degraded_reason", ""),
        "max_chunks": cap,
        "scanned_count": len(scanned),
        "matches": scanned,
        "local_only": True,
        "untrusted_content": True,
    }
