"""Orquestrador multi-turno com escolha de ferramentas revisada antes da execução (23.1)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
from copy import deepcopy
from pathlib import Path
from threading import RLock

from .autonomy import Autonomy
from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets

FILE_NAME = "tool-orchestrator.json"
VERSION = 1
MAX_FILE_BYTES = 262_144
MAX_SESSIONS = 30
MAX_TURNS = 10
REVIEW_TTL = 300
MAX_PENDING = 5
SESSION_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

DEFAULT_TOOLS: dict[str, dict] = {
    "search_memory": {
        "capability": "memory",
        "action": "search",
        "sub": None,
        "description": "Busca somente leitura no índice local de memória.",
        "untrusted_output": False,
    },
    "list_tasks": {
        "capability": "tasks",
        "action": "list",
        "sub": None,
        "description": "Lista tarefas locais do projeto atual.",
        "untrusted_output": False,
    },
    "create_note": {
        "capability": "notes",
        "action": "create",
        "sub": None,
        "description": "Cria nota local com revisão prévia.",
        "untrusted_output": False,
    },
    "summarize_feeds": {
        "capability": "connectors",
        "action": "digest",
        "sub": None,
        "description": "Consolida itens sincronizados de feeds como dado não confiável.",
        "untrusted_output": True,
    },
}


class ToolOrchestratorError(ValueError):
    """Erro de validação, catálogo fechado, teto ou revisão no orquestrador."""


def _digest(value: object) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _mask_obj(obj: object) -> object:
    if isinstance(obj, str):
        masked, _ = mask_secrets(obj, include_pii=False)
        return masked
    if isinstance(obj, list):
        return [_mask_obj(item) for item in obj]
    if isinstance(obj, dict):
        return {str(k)[:80]: _mask_obj(v) for k, v in obj.items()}
    return obj


class ToolOrchestrator:
    """Mostra cada chamada de ferramenta escolhida antes de executar por confirmação."""

    def __init__(
        self,
        data_dir: Path,
        *,
        autonomy: Autonomy | None = None,
        tools: dict[str, dict] | None = None,
        clock=time.time,
        mono=time.monotonic,
    ) -> None:
        self.data_dir = Path(data_dir)
        if not self.data_dir.is_absolute():
            raise ToolOrchestratorError("Pasta do orquestrador deve ser absoluta.")
        self.path = self.data_dir / FILE_NAME
        self._autonomy = autonomy
        self._tools = deepcopy(tools) if tools is not None else deepcopy(DEFAULT_TOOLS)
        self._clock = clock
        self._mono = mono
        self._lock = RLock()
        self._pending: dict[str, dict] = {}

    def _empty_state(self) -> dict:
        return {"version": VERSION, "sessions": {}}

    def _read(self) -> dict:
        if self.path.is_symlink():
            raise ToolOrchestratorError("Arquivo do orquestrador inválido.")
        if not self.path.exists():
            return self._empty_state()
        try:
            if self.path.stat().st_size > MAX_FILE_BYTES:
                raise ToolOrchestratorError("Arquivo do orquestrador excede 256 KiB.")
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ToolOrchestratorError("Arquivo do orquestrador ilegível.") from exc
        if (
            not isinstance(raw, dict)
            or raw.get("version") != VERSION
            or not isinstance(raw.get("sessions"), dict)
        ):
            raise ToolOrchestratorError("Formato do orquestrador inválido.")
        return raw

    def _write(self, state: dict) -> None:
        encoded = json.dumps(state, ensure_ascii=False, allow_nan=False)
        if len(encoded.encode("utf-8")) > MAX_FILE_BYTES:
            raise ToolOrchestratorError("Estado do orquestrador excede 256 KiB.")
        if self.path.is_symlink():
            raise ToolOrchestratorError("Arquivo do orquestrador inválido.")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{FILE_NAME}.{secrets.token_hex(6)}.tmp")
        try:
            with open(tmp, "x", encoding="utf-8") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.path)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def _expire(self) -> None:
        now = self._mono()
        self._pending = {k: v for k, v in self._pending.items() if v["expires"] > now}

    def propose_call(
        self,
        session_id: str,
        tool_name: str,
        arguments: dict | None = None,
        *,
        rationale: str = "",
        origin: str = "user",
    ) -> dict:
        if not isinstance(session_id, str) or not SESSION_ID_RE.fullmatch(session_id.strip()):
            raise ToolOrchestratorError("session_id inválido.")
        sid = session_id.strip()
        if not isinstance(tool_name, str) or tool_name not in self._tools:
            raise ToolOrchestratorError(f"Ferramenta não permitida no catálogo: {tool_name!r}")
        if arguments is not None and not isinstance(arguments, dict):
            raise ToolOrchestratorError("Argumentos da ferramenta devem ser um objeto JSON.")
        if origin not in {"user", "external"}:
            raise ToolOrchestratorError("Origem inválida (use user ou external).")
        clean_rationale, _ = mask_secrets(str(rationale or "").strip()[:500], include_pii=False)
        masked_args = _mask_obj(arguments or {})
        args_text = json.dumps(masked_args, ensure_ascii=False, sort_keys=True)
        inj = inspect_untrusted_text(f"{clean_rationale}\n{args_text}", source="tool_orchestrator")
        tool_spec = self._tools[tool_name]

        with self._lock:
            self._expire()
            if len(self._pending) >= MAX_PENDING:
                raise ToolOrchestratorError("Muitas chamadas pendentes; confirme ou aguarde.")
            state = self._read()
            existing = state["sessions"].get(sid)
            if existing is None and len(state["sessions"]) >= MAX_SESSIONS:
                raise ToolOrchestratorError(f"Limite de {MAX_SESSIONS} sessões atingido.")
            if existing is not None and len(existing.get("turns", [])) >= MAX_TURNS:
                raise ToolOrchestratorError(f"Limite de {MAX_TURNS} turnos na sessão atingido.")

            req_id = secrets.token_hex(16)
            request = {
                "session_id": sid,
                "tool_name": tool_name,
                "arguments": masked_args,
                "rationale": clean_rationale,
                "origin": origin,
            }
            sig = _digest({"id": req_id, "request": request})
            self._pending[req_id] = {
                "request": request,
                "hash": sig,
                "expires": self._mono() + REVIEW_TTL,
            }
            return {
                "request_id": req_id,
                "payload_hash": sig,
                "expires_in": REVIEW_TTL,
                "preview": {
                    "session_id": sid,
                    "tool_name": tool_name,
                    "description": tool_spec.get("description", ""),
                    "arguments": deepcopy(masked_args),
                    "rationale": clean_rationale,
                    "origin": origin,
                    "requires_confirmation": True,
                    "injection_suspicious": bool(inj["suspicious"]),
                },
            }

    def confirm_call(
        self,
        session_id: str,
        request_id: str,
        payload_hash: str,
        *,
        executor=None,
    ) -> dict:
        if (
            not isinstance(session_id, str)
            or not isinstance(request_id, str)
            or not isinstance(payload_hash, str)
        ):
            raise ToolOrchestratorError("Parâmetros de confirmação inválidos.")
        sid = session_id.strip()
        with self._lock:
            self._expire()
            entry = self._pending.get(request_id)
            if (
                entry is None
                or entry["request"]["session_id"] != sid
                or not secrets.compare_digest(entry["hash"], payload_hash)
            ):
                raise ToolOrchestratorError("Chamada pendente expirada, inválida ou já executada.")
            self._pending.pop(request_id, None)
            req = entry["request"]
            state = self._read()
            sess = state["sessions"].setdefault(
                sid, {"session_id": sid, "turns": [], "created_at": float(self._clock())}
            )
            if len(sess["turns"]) >= MAX_TURNS:
                raise ToolOrchestratorError(f"Limite de {MAX_TURNS} turnos na sessão atingido.")

            raw_obs = (
                executor(req["tool_name"], deepcopy(req["arguments"]))
                if executor is not None
                else {"summary": "Chamada confirmada (modo seco sem executor)."}
            )
            masked_obs = _mask_obj(raw_obs)
            obs_text = (
                masked_obs
                if isinstance(masked_obs, str)
                else json.dumps(masked_obs, ensure_ascii=False)
            )
            inj = inspect_untrusted_text(obs_text, source=f"tool:{req['tool_name']}")
            tool_spec = self._tools[req["tool_name"]]
            untrusted = bool(tool_spec.get("untrusted_output")) or req["origin"] == "external"

            turn = {
                "turn_index": len(sess["turns"]) + 1,
                "tool_name": req["tool_name"],
                "arguments": deepcopy(req["arguments"]),
                "rationale": req["rationale"],
                "observation": masked_obs,
                "untrusted_content": untrusted,
                "injection_suspicious": bool(inj["suspicious"]),
                "at": float(self._clock()),
            }
            sess["turns"].append(turn)
            sess["updated_at"] = turn["at"]
            self._write(state)
            return deepcopy(turn)

    def status(self) -> dict:
        with self._lock:
            self._expire()
            state = self._read()
            return {
                "tools": deepcopy(self._tools),
                "sessions": deepcopy(state["sessions"]),
                "pending_count": len(self._pending),
                "limits": {
                    "max_sessions": MAX_SESSIONS,
                    "max_turns": MAX_TURNS,
                    "review_ttl": REVIEW_TTL,
                },
            }
