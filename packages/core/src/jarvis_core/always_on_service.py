"""Gerenciamento revisado do serviço sempre ativo (Fase 22.1), fora do backup ZIP."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
import sys
import time
from copy import deepcopy
from pathlib import Path
from threading import RLock

from .autonomy import Autonomy

FILE_NAME = "always-on-service.json"
VERSION = 1
MAX_FILE_BYTES = 65_536
REVIEW_TTL = 300
MAX_PENDING = 3


class AlwaysOnServiceError(ValueError):
    """Erro de validação, revisão ou persistência do serviço sempre ativo."""


def _digest(value: object) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def build_windows_task_command(task_name: str, core_entry: str) -> list[str]:
    """Monta comando seguro sem shell para tarefa de usuário no Agendador do Windows."""
    return [
        "schtasks",
        "/Create",
        "/SC",
        "ONLOGON",
        "/TN",
        task_name,
        "/TR",
        core_entry,
        "/F",
    ]


def write_windows_launcher(data_dir: Path, python: Path, source: Path) -> Path:
    """Grava um .cmd local que sobe só o core, sem janela, modelo ou microfone."""
    if not data_dir.is_absolute() or not python.is_absolute() or not source.is_absolute():
        raise AlwaysOnServiceError("Caminhos do serviço devem ser absolutos.")
    launcher = data_dir / "always-on-launch.cmd"
    stop_flag = data_dir / "always-on-stop.flag"
    lines = [
        "@echo off",
        f'set "PYTHONPATH={source}"',
        f'set "JARVIS_DATA_DIR={data_dir}"',
        f'if exist "{stop_flag}" del /f /q "{stop_flag}"',
        "set tries=0",
        "set wait=5",
        ":jarvis_loop",
        f'if exist "{stop_flag}" goto jarvis_end',
        f'"{python}" -m jarvis_core.server --background',
        f'if exist "{stop_flag}" goto jarvis_end',
        "set /a tries+=1",
        "if %tries% GEQ 8 goto jarvis_giveup",
        "timeout /t %wait% /nobreak >nul",
        "if %wait% LSS 60 set /a wait=wait*2",
        "if %wait% GTR 60 set wait=60",
        "goto jarvis_loop",
        ":jarvis_giveup",
        (
            "echo Jarvis: o core caiu 8 vezes; o laco parou. > "
            + f'"{data_dir / "always-on-restart-stopped.flag"}"'
        ),
        ":jarvis_end",
        "",
    ]
    launcher.write_text("\r\n".join(lines), encoding="utf-8")
    return launcher


def default_service_runner(data_dir: Path, python: Path | None = None, source: Path | None = None):
    """Runner real: no Windows registra tarefa ONLOGON; nos testes o chamador injeta outro."""

    def run(op: str, cfg: dict) -> None:
        task_name = str(cfg.get("task_name") or "Jarvis3AlwaysOn")
        if sys.platform != "win32":
            return
        if op == "install":
            if python is None or source is None:
                raise AlwaysOnServiceError("Python e código do core são obrigatórios no Windows.")
            launcher = write_windows_launcher(data_dir, python, source)
            command = build_windows_task_command(task_name, str(launcher))
            created = subprocess.run(command, check=False, capture_output=True, text=True)
            if created.returncode != 0:
                raise AlwaysOnServiceError("Não foi possível registrar a tarefa do Windows.")
            subprocess.run(
                ["schtasks", "/Run", "/TN", task_name],
                check=False,
                capture_output=True,
                text=True,
            )
            return
        if op in {"uninstall", "stop"}:
            subprocess.run(
                ["schtasks", "/End", "/TN", task_name],
                check=False,
                capture_output=True,
                text=True,
            )
            if op == "uninstall":
                subprocess.run(
                    ["schtasks", "/Delete", "/TN", task_name, "/F"],
                    check=False,
                    capture_output=True,
                    text=True,
                )
            return
        raise AlwaysOnServiceError("Operação de serviço inválida.")

    return run


class AlwaysOnService:
    """Controla o ciclo de vida do core sempre ativo com revisão e botão Parar tudo."""

    def __init__(
        self,
        data_dir: Path,
        *,
        autonomy: Autonomy | None = None,
        service_runner=None,
        clock=time.time,
        mono=time.monotonic,
    ) -> None:
        self.data_dir = Path(data_dir)
        if not self.data_dir.is_absolute():
            raise AlwaysOnServiceError("Pasta do serviço sempre ativo deve ser absoluta.")
        self.path = self.data_dir / FILE_NAME
        self._autonomy = autonomy
        self._service_runner = service_runner
        self._clock = clock
        self._mono = mono
        self._lock = RLock()
        self._pending: dict[str, dict] = {}

    def _default_state(self) -> dict:
        return {
            "version": VERSION,
            "enabled": False,
            "state": "stopped",
            "restart_survives": False,
            "platform": sys.platform,
            "task_name": "Jarvis3AlwaysOn",
            "channels_enabled": [],
            "last_heartbeat": None,
            "updated_at": None,
            "stop_reason": "",
        }

    def _read(self) -> dict:
        if self.path.is_symlink():
            raise AlwaysOnServiceError("Arquivo do serviço sempre ativo inválido.")
        if not self.path.exists():
            return self._default_state()
        try:
            if self.path.stat().st_size > MAX_FILE_BYTES:
                raise AlwaysOnServiceError("Estado do serviço excede 64 KiB.")
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise AlwaysOnServiceError("Estado do serviço sempre ativo ilegível.") from exc
        if not isinstance(raw, dict) or raw.get("version") != VERSION:
            raise AlwaysOnServiceError("Formato do serviço sempre ativo inválido.")
        return raw

    def _write(self, state: dict) -> None:
        encoded = json.dumps(state, ensure_ascii=False, allow_nan=False)
        if len(encoded.encode("utf-8")) > MAX_FILE_BYTES:
            raise AlwaysOnServiceError("Estado do serviço excede 64 KiB.")
        if self.path.is_symlink():
            raise AlwaysOnServiceError("Arquivo do serviço sempre ativo inválido.")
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

    def prepare(self, action: str, payload: dict | None = None) -> dict:
        """Prepara revisão de uso único para ligar (enable) ou desligar (disable)."""
        if action not in {"enable", "disable"}:
            raise AlwaysOnServiceError("Ação de serviço inválida (use enable ou disable).")
        if payload is not None and not isinstance(payload, dict):
            raise AlwaysOnServiceError("Payload do serviço deve ser objeto.")
        data = payload or {}
        channels = data.get("channels", [])
        if not isinstance(channels, list) or any(not isinstance(c, str) for c in channels):
            raise AlwaysOnServiceError("Lista de canais inválida.")
        clean_channels = [c.strip()[:40] for c in channels if c.strip()][:10]
        task_name = str(data.get("task_name") or "Jarvis3AlwaysOn").strip()[:64]
        if not task_name or any(ord(ch) < 32 for ch in task_name):
            raise AlwaysOnServiceError("Nome da tarefa do sistema inválido.")

        request = {
            "action": action,
            "task_name": task_name,
            "channels": clean_channels,
        }
        req_id = secrets.token_hex(16)
        sig = _digest({"id": req_id, "request": request})
        preview = {
            "action": action,
            "task_name": task_name,
            "channels": clean_channels,
            "backup_included": False,
            "effect": (
                "Registra serviço do usuário em segundo plano mantendo canais e agendas ativos."
                if action == "enable"
                else "Remove registro do serviço em segundo plano e interrompe execução contínua."
            ),
        }
        with self._lock:
            self._expire()
            if len(self._pending) >= MAX_PENDING:
                raise AlwaysOnServiceError("Descarte ou conclua revisões anteriores antes.")
            self._pending[req_id] = {
                "request": request,
                "hash": sig,
                "expires": self._mono() + REVIEW_TTL,
            }
        return {
            "request_id": req_id,
            "payload_hash": sig,
            "expires_in": REVIEW_TTL,
            "preview": preview,
        }

    def confirm(self, request_id: str, payload_hash: str) -> dict:
        """Confirma ação revisada de uso único e persiste estado."""
        if not isinstance(request_id, str) or not isinstance(payload_hash, str):
            raise AlwaysOnServiceError("Token de confirmação inválido.")
        with self._lock:
            self._expire()
            entry = self._pending.get(request_id)
            if entry is None or not secrets.compare_digest(entry["hash"], payload_hash):
                raise AlwaysOnServiceError("Revisão expirada, inválida ou já consumida.")
            self._pending.pop(request_id, None)
            req = entry["request"]
            state = self._read()
            now = float(self._clock())

            if self._service_runner is not None:
                op = "install" if req["action"] == "enable" else "uninstall"
                self._service_runner(op, deepcopy(req))

            stop_flag = self.data_dir / "always-on-stop.flag"
            if req["action"] == "enable":
                if stop_flag.exists():
                    stop_flag.unlink()
                state["enabled"] = True
                state["state"] = "running"
                state["restart_survives"] = True
                state["task_name"] = req["task_name"]
                state["channels_enabled"] = list(req["channels"])
                state["last_heartbeat"] = now
                state["stop_reason"] = ""
            else:
                stop_flag.write_text("stopped\n", encoding="utf-8")
                state["enabled"] = False
                state["state"] = "stopped"
                state["restart_survives"] = False
                state["channels_enabled"] = []
                state["stop_reason"] = "disabled_by_user"
            state["updated_at"] = now
            self._write(state)
            return deepcopy(state)

    def stop_all(self, reason: str = "user_stop") -> dict:
        """Botão Parar emergência: desliga serviço, canais e autonomia imediatamente."""
        clean_reason = str(reason or "user_stop").strip()[:120] or "user_stop"
        with self._lock:
            self._pending.clear()
            state = self._read()
            if self._service_runner is not None:
                self._service_runner("stop", {"task_name": state.get("task_name")})
            if self._autonomy is not None:
                self._autonomy.stop()
            stop_flag = self.data_dir / "always-on-stop.flag"
            stop_flag.write_text("stopped\n", encoding="utf-8")
            now = float(self._clock())
            state["enabled"] = False
            state["state"] = "stopped"
            state["restart_survives"] = False
            state["channels_enabled"] = []
            state["stop_reason"] = clean_reason
            state["updated_at"] = now
            self._write(state)
            return deepcopy(state)

    def heartbeat(self) -> dict:
        """Atualiza batimento quando o serviço está ativo."""
        with self._lock:
            state = self._read()
            if not state.get("enabled"):
                raise AlwaysOnServiceError("Serviço sempre ativo está desligado.")
            state["state"] = "running"
            state["last_heartbeat"] = float(self._clock())
            self._write(state)
            return deepcopy(state)

    def status(self) -> dict:
        with self._lock:
            state = self._read()
            return {
                **deepcopy(state),
                "backup_included": False,
                "windows_task_preview": build_windows_task_command(
                    state.get("task_name", "Jarvis3AlwaysOn"),
                    str(self.data_dir / "always-on-launch.cmd"),
                ),
                "background_core": True,
                "ui_in_background": False,
            }
