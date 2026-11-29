"""Ferramentas HTTP com guarda SSRF e consulta SQL em SQLite/PostgreSQL (Fase 24.5).

- HTTP somente leitura (``GET`` / ``HEAD``) valida URL HTTPS pública na porta 443 via
  ``ssrf_guard``, bloqueia redirecionamentos não validados, limita corpo a 64 KiB, mascara
  segredos e marca resposta como ``untrusted_content: true``.
- Verbos HTTP mutantes (``POST``, ``PUT``, ``PATCH``, ``DELETE``) exigem preparação com prévia e
  confirmação de uso único vinculada ao ``project_id``, gerando ``ExecutionReceipt``.
- SQL em SQLite reutiliza ``knowledge_query.run_readonly_sql``; PostgreSQL valida única instrução
  ``SELECT``/``WITH``, mascara credenciais do DSN e opera em modo somente leitura por padrão.
"""

from __future__ import annotations

import ipaddress
import json
import os
import secrets
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from threading import Lock
from typing import Any, Callable
from urllib.parse import urlsplit

from . import knowledge_query
from .prompt_injection import inspect_untrusted_text
from .receipts import EffectState, ExecutionReceipt
from .secret_scanner import mask_secrets
from .ssrf_guard import (
    MAX_REDIRECT_HOPS,
    SSRFError,
    build_pinned_https_opener,
    validate_public_https_url,
    validate_redirect_target,
)

MAX_HTTP_BODY_BYTES = 64 * 1024
MAX_HTTP_REQUEST_BYTES = 32 * 1024
MAX_HEADERS = 20
DEFAULT_TIMEOUT_S = 10.0
MAX_TIMEOUT_S = 30.0
REVIEW_TTL_SECONDS = 300
READONLY_HTTP_METHODS = frozenset({"GET", "HEAD"})
MUTATING_HTTP_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_BLOCKED_PG_HOSTS = frozenset(
    {"169.254.169.254", "metadata", "metadata.google.internal", "metadata.goog"}
)


class HttpSqlToolError(ValueError):
    """Erro de validação, SSRF, SQL ou confirmação nas ferramentas HTTP/SQL."""


def _sanitize_headers(headers: dict[str, Any] | None) -> dict[str, str]:
    if not headers:
        return {}
    if not isinstance(headers, dict) or len(headers) > MAX_HEADERS:
        raise HttpSqlToolError(f"Cabeçalhos devem ser um objeto com até {MAX_HEADERS} chaves.")
    clean: dict[str, str] = {}
    for k, v in headers.items():
        name = str(k or "").strip()
        val = str(v or "")
        if not name or any(ch in name or ch in val for ch in ("\r", "\n", "\0")):
            raise HttpSqlToolError("Cabeçalho HTTP contém caracteres inválidos.")
        clean[name[:120]] = val[:1000]
    return clean


def _default_http_fetcher(
    url: str,
    method: str,
    headers: dict[str, str],
    body: bytes | None,
    timeout_s: float,
) -> dict[str, Any]:
    opener = build_pinned_https_opener()
    current_url = validate_public_https_url(url)
    req_headers = {"User-Agent": "Jarvis-Core/3.0", **headers}
    for _ in range(MAX_REDIRECT_HOPS + 1):
        req = urllib.request.Request(
            current_url,
            data=body,
            headers=req_headers,
            method=method,
        )
        try:
            with opener.open(req, timeout=timeout_s) as resp:
                raw = resp.read(MAX_HTTP_BODY_BYTES + 1)
                resp_headers = {k: v for k, v in resp.headers.items()}
                status = int(resp.status)
                return {
                    "status": status,
                    "url": current_url,
                    "headers": resp_headers,
                    "body": raw[:MAX_HTTP_BODY_BYTES].decode("utf-8", errors="replace"),
                    "truncated": len(raw) > MAX_HTTP_BODY_BYTES,
                }
        except urllib.error.HTTPError as exc:
            if exc.code in {301, 302, 303, 307, 308} and method in READONLY_HTTP_METHODS:
                location = exc.headers.get("Location", "") if exc.headers else ""
                exc.close()
                current_url = validate_redirect_target(current_url, location)
                continue
            raw = exc.read(MAX_HTTP_BODY_BYTES)
            status = int(exc.code)
            exc.close()
            return {
                "status": status,
                "url": current_url,
                "headers": {},
                "body": raw.decode("utf-8", errors="replace"),
                "truncated": False,
            }
        except (urllib.error.URLError, SSRFError, TimeoutError, OSError) as exc:
            raise HttpSqlToolError(f"Falha na requisição HTTPS: {exc}") from exc
    raise HttpSqlToolError("Número máximo de redirecionamentos excedido.")


def _scan_http_response(raw_res: dict[str, Any]) -> dict[str, Any]:
    body_text = str(raw_res.get("body") or "")[:MAX_HTTP_BODY_BYTES]
    masked_body, _ = mask_secrets(body_text)
    inj = inspect_untrusted_text(body_text, source="http_tool")
    raw_headers = raw_res.get("headers") or {}
    masked_headers = {
        str(k)[:120]: mask_secrets(str(v)[:500])[0]
        for k, v in list(raw_headers.items())[:MAX_HEADERS]
    }
    return {
        "status": int(raw_res.get("status", 200)),
        "url": str(raw_res.get("url") or ""),
        "headers": masked_headers,
        "body": masked_body,
        "truncated": bool(raw_res.get("truncated", False)),
        "untrusted_content": True,
        "injection_warnings": list(inj["signals"]),
    }


def http_readonly_request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, Any] | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    fetcher: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Executa ``GET`` ou ``HEAD`` público com guarda SSRF e saneamento da resposta."""
    verb = str(method or "GET").strip().upper()
    if verb not in READONLY_HTTP_METHODS:
        raise HttpSqlToolError(
            "Requisição direta aceita apenas GET ou HEAD; métodos mutantes exigem confirmação."
        )
    try:
        validated_url = validate_public_https_url(url)
    except SSRFError as exc:
        raise HttpSqlToolError(f"URL bloqueada pela guarda SSRF: {exc}") from exc
    timeout = max(0.5, min(float(timeout_s), MAX_TIMEOUT_S))
    clean_headers = _sanitize_headers(headers)
    impl = fetcher or _default_http_fetcher
    raw_res = impl(validated_url, verb, clean_headers, None, timeout)
    return _scan_http_response(raw_res)


def _validate_postgres_dsn(dsn: str) -> tuple[str, str]:
    if not isinstance(dsn, str) or not dsn.strip() or len(dsn) > 1024:
        raise HttpSqlToolError("Informe um DSN PostgreSQL válido (até 1024 caracteres).")
    if any(ch in dsn for ch in ("\r", "\n", "\0")):
        raise HttpSqlToolError("DSN contém caracteres inválidos.")
    parsed = urlsplit(dsn.strip())
    if parsed.scheme not in {"postgres", "postgresql"} or not parsed.hostname:
        raise HttpSqlToolError("DSN PostgreSQL deve usar esquema postgres:// ou postgresql://.")
    host = parsed.hostname.lower()
    if host in _BLOCKED_PG_HOSTS:
        raise HttpSqlToolError("Host de metadados bloqueado no DSN PostgreSQL.")
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        addr = None
    if addr is not None and addr.is_link_local:
        raise HttpSqlToolError("Endereço link-local bloqueado no DSN PostgreSQL.")
    port = parsed.port or 5432
    dbname = parsed.path.lstrip("/") or "postgres"
    masked = f"{parsed.scheme}://{parsed.username or 'user'}:***@{host}:{port}/{dbname}"
    return dsn.strip(), masked


def _default_postgres_runner(dsn: str, sql: str, max_rows: int) -> dict[str, Any]:
    limited_sql = f"SELECT row_to_json(t) FROM ({sql}) AS t LIMIT {int(max_rows)}"
    env = dict(os.environ)
    env["PGOPTIONS"] = "-c default_transaction_read_only=on"
    try:
        proc = subprocess.run(
            ["psql", dsn, "--no-psqlrc", "-X", "-t", "-A", "-c", limited_sql],
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
            check=False,
        )
    except FileNotFoundError as exc:
        raise HttpSqlToolError("Cliente 'psql' não encontrado neste ambiente.") from exc
    except subprocess.TimeoutExpired as exc:
        raise HttpSqlToolError("Consulta PostgreSQL excedeu tempo limite.") from exc
    if proc.returncode != 0:
        err = mask_secrets(proc.stderr or "Erro ao executar consulta PostgreSQL.")[0][:300]
        raise HttpSqlToolError(err)
    rows = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            rows.append({"raw": line[:500]})
    columns = list(rows[0].keys()) if rows and isinstance(rows[0], dict) else []
    return {"columns": columns, "rows": rows[:max_rows]}


def query_sqlite(
    db_path: str | Path,
    sql: str,
    *,
    max_rows: int = knowledge_query.DEFAULT_MAX_ROWS,
) -> dict[str, Any]:
    """Delega consulta SQLite estritamente somente leitura para ``knowledge_query``."""
    try:
        res = knowledge_query.run_readonly_sql(Path(db_path), sql, max_rows=max_rows)
    except knowledge_query.KnowledgeQueryError as exc:
        raise HttpSqlToolError(str(exc)) from exc
    return {
        "engine": "sqlite",
        "read_only": True,
        "untrusted_content": True,
        **res,
    }


def query_postgres(
    dsn: str,
    sql: str,
    *,
    max_rows: int = knowledge_query.DEFAULT_MAX_ROWS,
    runner: Callable[[str, str, int], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Executa consulta PostgreSQL somente leitura (``SELECT``/``WITH`` único)."""
    try:
        clean_sql = knowledge_query._validate_single_select(sql)
    except knowledge_query.KnowledgeQueryError as exc:
        raise HttpSqlToolError(str(exc)) from exc
    clean_dsn, masked_dsn = _validate_postgres_dsn(dsn)
    limit = max(1, min(int(max_rows), knowledge_query.MAX_ROWS_LIMIT))
    impl = runner or _default_postgres_runner
    raw = impl(clean_dsn, clean_sql, limit)
    columns = [str(c)[:120] for c in list(raw.get("columns") or [])]
    rows = list(raw.get("rows") or [])[:limit]
    return {
        "engine": "postgresql",
        "read_only": True,
        "target": masked_dsn,
        "sql": clean_sql,
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "untrusted_content": True,
    }


class HttpSqlToolService:
    """Gerencia confirmações de uso único para mutações HTTP por projeto."""

    def __init__(self, *, fetcher: Callable[..., dict[str, Any]] | None = None) -> None:
        self._fetcher = fetcher or _default_http_fetcher
        self._lock = Lock()
        self._pending: dict[str, dict[str, Any]] = {}

    def reset_pending(self, project_id: str | None = None) -> None:
        with self._lock:
            if project_id is None:
                self._pending.clear()
            else:
                for token in [
                    k for k, v in self._pending.items() if v.get("project_id") == project_id
                ]:
                    self._pending.pop(token, None)

    def prepare_http_mutation(
        self,
        project_id: str,
        *,
        url: str,
        method: str,
        headers: dict[str, Any] | None = None,
        body: str = "",
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ) -> dict[str, Any]:
        if not project_id:
            raise HttpSqlToolError("project_id é obrigatório.")
        verb = str(method or "").strip().upper()
        if verb not in MUTATING_HTTP_METHODS:
            raise HttpSqlToolError(
                "Método HTTP mutante inválido; use POST, PUT, PATCH ou DELETE."
            )
        try:
            validated_url = validate_public_https_url(url)
        except SSRFError as exc:
            raise HttpSqlToolError(f"URL bloqueada pela guarda SSRF: {exc}") from exc
        clean_headers = _sanitize_headers(headers)
        raw_body = str(body or "")
        if len(raw_body.encode("utf-8")) > MAX_HTTP_REQUEST_BYTES:
            raise HttpSqlToolError("Corpo da requisição excede 32 KiB.")
        timeout = max(0.5, min(float(timeout_s), MAX_TIMEOUT_S))

        masked_headers = {k: mask_secrets(v)[0] for k, v in clean_headers.items()}
        masked_body, secret_hits = mask_secrets(raw_body)
        token = secrets.token_urlsafe(24)

        with self._lock:
            now = time.monotonic()
            for key in [k for k, v in self._pending.items() if v["expires_at"] <= now]:
                self._pending.pop(key, None)
            self._pending[token] = {
                "project_id": project_id,
                "url": validated_url,
                "method": verb,
                "headers": clean_headers,
                "body_bytes": raw_body.encode("utf-8"),
                "timeout_s": timeout,
                "expires_at": now + REVIEW_TTL_SECONDS,
            }

        return {
            "confirmation_token": token,
            "project_id": project_id,
            "requires_confirmation": True,
            "preview": {
                "method": verb,
                "url": validated_url,
                "headers": masked_headers,
                "body_preview": masked_body[:1000],
                "secret_warnings": len(secret_hits),
            },
        }

    def confirm_http_mutation(self, project_id: str, confirmation_token: str) -> dict[str, Any]:
        if not confirmation_token:
            raise HttpSqlToolError("confirmation_token é obrigatório.")
        with self._lock:
            pending = self._pending.pop(confirmation_token, None)
        if pending is None:
            raise HttpSqlToolError("Requisição pendente não encontrada ou já confirmada.")
        if pending["expires_at"] <= time.monotonic():
            raise HttpSqlToolError("Requisição HTTP expirada.")
        if pending["project_id"] != project_id:
            raise HttpSqlToolError("Token HTTP pertence a outro projeto.")

        raw_res = self._fetcher(
            pending["url"],
            pending["method"],
            pending["headers"],
            pending["body_bytes"],
            pending["timeout_s"],
        )
        scanned = _scan_http_response(raw_res)
        host = urlsplit(pending["url"]).hostname or ""
        receipt = ExecutionReceipt(
            state=EffectState.CONFIRMED,
            message=f"Requisição {pending['method']} executada em {host}.",
            evidence={
                "state_verified": True,
                "capability": "http_tool",
                "method": pending["method"],
                "status": scanned["status"],
                "host": host,
            },
        )
        return {
            "response": scanned,
            "receipt": {
                "id": receipt.id,
                "state": str(receipt.state),
                "message": receipt.message,
                "evidence": dict(receipt.evidence),
            },
        }
