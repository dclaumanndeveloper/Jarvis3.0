"""Ponte revisada para delegar tarefas a agentes de código numa cópia Git isolada (23.6)."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
import time
from copy import deepcopy
from pathlib import Path
from threading import RLock

from .secret_scanner import mask_secrets

FILE_NAME = "code-agent-bridge.json"
VERSION = 1
MAX_FILE_BYTES = 131_072
MAX_RUNS = 30
REVIEW_TTL = 300
MAX_PENDING = 3
PROVIDERS = frozenset({"claude_agent_sdk", "opencode", "openhands"})


class CodeAgentBridgeError(ValueError):
    """Erro de validação, isolamento Git ou execução na ponte de agentes de código."""


def _digest(value: object) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _build_argv(provider: str, prompt: str) -> list[str]:
    if provider == "claude_agent_sdk":
        return ["claude", "-p", prompt]
    if provider == "opencode":
        return ["opencode", "run", prompt]
    return ["openhands", "--task", prompt]


class CodeAgentBridge:
    """Delega tarefas revisadas para CLI externo apenas em cópia Git isolada."""

    def __init__(
        self,
        data_dir: Path,
        *,
        main_repo_dir: Path | None = None,
        command_runner=None,
        clock=time.time,
        mono=time.monotonic,
    ) -> None:
        self.data_dir = Path(data_dir)
        if not self.data_dir.is_absolute():
            raise CodeAgentBridgeError("Pasta da ponte de código deve ser absoluta.")
        self.path = self.data_dir / FILE_NAME
        self._main_repo_dir = (
            Path(main_repo_dir).resolve() if main_repo_dir is not None else None
        )
        self._command_runner = command_runner
        self._clock = clock
        self._mono = mono
        self._lock = RLock()
        self._pending: dict[str, dict] = {}

    def _empty_state(self) -> dict:
        return {"version": VERSION, "runs": []}

    def _read(self) -> dict:
        if self.path.is_symlink():
            raise CodeAgentBridgeError("Arquivo da ponte de código inválido.")
        if not self.path.exists():
            return self._empty_state()
        try:
            if self.path.stat().st_size > MAX_FILE_BYTES:
                raise CodeAgentBridgeError("Histórico da ponte excede 128 KiB.")
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise CodeAgentBridgeError("Histórico da ponte ilegível.") from exc
        if (
            not isinstance(raw, dict)
            or raw.get("version") != VERSION
            or not isinstance(raw.get("runs"), list)
        ):
            raise CodeAgentBridgeError("Formato do histórico da ponte inválido.")
        return raw

    def _write(self, state: dict) -> None:
        encoded = json.dumps(state, ensure_ascii=False, allow_nan=False)
        if len(encoded.encode("utf-8")) > MAX_FILE_BYTES:
            raise CodeAgentBridgeError("Histórico da ponte excede 128 KiB.")
        if self.path.is_symlink():
            raise CodeAgentBridgeError("Arquivo da ponte de código inválido.")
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

    def _validate_isolated_repo(self, isolated_repo_dir: str) -> Path:
        if not isinstance(isolated_repo_dir, str) or not isolated_repo_dir.strip():
            raise CodeAgentBridgeError("Informe o caminho absoluto da cópia Git isolada.")
        target = Path(isolated_repo_dir.strip())
        if not target.is_absolute() or target.is_symlink() or not target.is_dir():
            raise CodeAgentBridgeError("Cópia Git isolada deve ser um diretório absoluto válido.")
        resolved = target.resolve()
        if not (resolved / ".git").exists():
            raise CodeAgentBridgeError("O diretório informado não contém repositório .git isolado.")
        if self._main_repo_dir is not None and resolved == self._main_repo_dir:
            raise CodeAgentBridgeError(
                "Delegação bloqueada no repositório principal; use uma cópia Git isolada."
            )
        return resolved

    def _expire(self) -> None:
        now = self._mono()
        self._pending = {k: v for k, v in self._pending.items() if v["expires"] > now}

    def prepare_delegation(
        self,
        provider: str,
        isolated_repo_dir: str,
        task_prompt: str,
        *,
        timeout_seconds: int = 300,
    ) -> dict:
        if provider not in PROVIDERS:
            raise CodeAgentBridgeError(
                "Provedor inválido (use claude_agent_sdk, opencode ou openhands)."
            )
        resolved_repo = self._validate_isolated_repo(isolated_repo_dir)
        if not isinstance(task_prompt, str) or not task_prompt.strip() or len(task_prompt) > 4000:
            raise CodeAgentBridgeError("task_prompt deve ter entre 1 e 4000 caracteres.")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, int)
            or not 10 <= timeout_seconds <= 900
        ):
            raise CodeAgentBridgeError("timeout_seconds deve ficar entre 10 e 900.")

        masked_prompt, _ = mask_secrets(task_prompt.strip(), include_pii=False)
        argv = _build_argv(provider, masked_prompt)
        request = {
            "provider": provider,
            "isolated_repo_dir": str(resolved_repo),
            "task_prompt": masked_prompt,
            "argv": argv,
            "timeout_seconds": timeout_seconds,
        }
        with self._lock:
            self._expire()
            if len(self._pending) >= MAX_PENDING:
                raise CodeAgentBridgeError("Muitas delegações pendentes.")
            req_id = secrets.token_hex(16)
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
                    "provider": provider,
                    "isolated_repo_dir": str(resolved_repo),
                    "argv": list(argv),
                    "timeout_seconds": timeout_seconds,
                    "requires_confirmation": True,
                },
            }

    def confirm_delegation(self, request_id: str, payload_hash: str) -> dict:
        if not isinstance(request_id, str) or not isinstance(payload_hash, str):
            raise CodeAgentBridgeError("Token de delegação inválido.")
        with self._lock:
            self._expire()
            entry = self._pending.get(request_id)
            if entry is None or not secrets.compare_digest(entry["hash"], payload_hash):
                raise CodeAgentBridgeError("Delegação expirada, inválida ou já executada.")
            self._pending.pop(request_id, None)
            req = entry["request"]

        state_label = "completed"
        output = ""
        try:
            if self._command_runner is not None:
                output = str(
                    self._command_runner(
                        list(req["argv"]),
                        req["isolated_repo_dir"],
                        req["timeout_seconds"],
                    )
                )
            else:
                proc = subprocess.run(
                    req["argv"],
                    cwd=req["isolated_repo_dir"],
                    timeout=req["timeout_seconds"],
                    shell=False,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                output = (proc.stdout or "") + (proc.stderr or "")
                if proc.returncode != 0:
                    state_label = "failed"
        except (TimeoutError, subprocess.TimeoutExpired):
            state_label = "uncertain"
            output = "Tempo esgotado após despacho; estado incerto, nunca repetido."
        except OSError as exc:
            state_label = "failed"
            output = f"Binário CLI indisponível: {exc}"

        masked_out, _ = mask_secrets(output[:2000], include_pii=False)
        record = {
            "run_id": secrets.token_hex(12),
            "provider": req["provider"],
            "isolated_repo_dir": req["isolated_repo_dir"],
            "state": state_label,
            "output": masked_out,
            "at": float(self._clock()),
        }
        with self._lock:
            state = self._read()
            state["runs"].append(record)
            if len(state["runs"]) > MAX_RUNS:
                state["runs"] = state["runs"][-MAX_RUNS:]
            self._write(state)
        return deepcopy(record)

    def status(self) -> dict:
        with self._lock:
            self._expire()
            return {
                "providers": sorted(PROVIDERS),
                "runs": deepcopy(list(reversed(self._read()["runs"]))),
                "pending_count": len(self._pending),
            }
