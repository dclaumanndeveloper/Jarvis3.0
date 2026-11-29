"""Laço ReAct revisado e CodeAct em Windows Sandbox descartável (Fase 23.2)."""

from __future__ import annotations

import hashlib
import json
import secrets
import subprocess
import sys
import tempfile
import time
from copy import deepcopy
from pathlib import Path
from threading import RLock
from xml.sax.saxutils import escape

from . import plugin_vm
from .secret_scanner import mask_secrets

MAX_REACT_ITERATIONS = 8
MAX_CODE_BYTES = 16_384
REVIEW_TTL = 300
MAX_PENDING = 5
INSIDE = r"C:\Jarvis"


class ReactCodeActError(ValueError):
    """Erro de validação, teto, sandbox ou confirmação em ReAct / CodeAct."""


def _digest(value: object) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def build_codeact_wsb(python_dir: Path | str, input_dir: Path | str, output_dir: Path | str) -> str:
    """Gera manifesto .wsb do Windows Sandbox sem rede e com clipboard desativado."""
    command = (
        f'cmd.exe /c "set PYTHONDONTWRITEBYTECODE=1&& set PYTHONUTF8=1&& '
        f"mkdir {INSIDE}\\work & cd /d {INSIDE}\\work && "
        f"{INSIDE}\\python\\python.exe -I {INSIDE}\\in\\script.py "
        f"> {INSIDE}\\out\\result.txt 2> {INSIDE}\\out\\err.txt & "
        f'echo done> {INSIDE}\\out\\done.txt & shutdown /s /t 0"'
    )
    return "\n".join(
        [
            "<Configuration>",
            "  <VGpu>Disable</VGpu>",
            "  <Networking>Disable</Networking>",
            "  <AudioInput>Disable</AudioInput>",
            "  <VideoInput>Disable</VideoInput>",
            "  <ProtectedClient>Enable</ProtectedClient>",
            "  <PrinterRedirection>Disable</PrinterRedirection>",
            "  <ClipboardRedirection>Disable</ClipboardRedirection>",
            f"  <MemoryInMB>{plugin_vm.MEMORY_MB}</MemoryInMB>",
            "  <MappedFolders>",
            "    <MappedFolder>",
            f"      <HostFolder>{escape(str(python_dir))}</HostFolder>",
            f"      <SandboxFolder>{INSIDE}\\python</SandboxFolder>",
            "      <ReadOnly>true</ReadOnly>",
            "    </MappedFolder>",
            "    <MappedFolder>",
            f"      <HostFolder>{escape(str(input_dir))}</HostFolder>",
            f"      <SandboxFolder>{INSIDE}\\in</SandboxFolder>",
            "      <ReadOnly>true</ReadOnly>",
            "    </MappedFolder>",
            "    <MappedFolder>",
            f"      <HostFolder>{escape(str(output_dir))}</HostFolder>",
            f"      <SandboxFolder>{INSIDE}\\out</SandboxFolder>",
            "      <ReadOnly>false</ReadOnly>",
            "    </MappedFolder>",
            "  </MappedFolders>",
            f"  <LogonCommand><Command>{escape(command)}</Command></LogonCommand>",
            "</Configuration>",
        ]
    )


class ReactLoop:
    """Laço pensamento -> proposta -> confirmação -> observação limitado e revisado."""

    def __init__(self, *, max_iterations: int = MAX_REACT_ITERATIONS, mono=time.monotonic) -> None:
        if (
            isinstance(max_iterations, bool)
            or not isinstance(max_iterations, int)
            or not 1 <= max_iterations <= MAX_REACT_ITERATIONS
        ):
            raise ReactCodeActError(f"max_iterations deve estar entre 1 e {MAX_REACT_ITERATIONS}.")
        self.max_iterations = max_iterations
        self._mono = mono
        self._lock = RLock()
        self._pending: dict[str, dict] = {}
        self.history: list[dict] = []

    def _expire(self) -> None:
        now = self._mono()
        self._pending = {k: v for k, v in self._pending.items() if v["expires"] > now}

    def propose_step(self, thought: str, action: dict) -> dict:
        if not isinstance(thought, str) or not thought.strip() or len(thought) > 2000:
            raise ReactCodeActError("Pensamento ReAct deve ter entre 1 e 2000 caracteres.")
        if not isinstance(action, dict) or not str(action.get("tool") or "").strip():
            raise ReactCodeActError("Ação ReAct exige objeto com campo tool.")
        masked_thought, _ = mask_secrets(thought.strip(), include_pii=False)
        tool = str(action["tool"]).strip()[:80]
        args = action.get("arguments")
        if args is not None and not isinstance(args, dict):
            raise ReactCodeActError("Argumentos da ação ReAct devem ser objeto.")
        clean_action = {"tool": tool, "arguments": deepcopy(args or {})}

        with self._lock:
            self._expire()
            if len(self.history) >= self.max_iterations:
                raise ReactCodeActError(f"Teto de {self.max_iterations} iterações ReAct atingido.")
            if len(self._pending) >= MAX_PENDING:
                raise ReactCodeActError("Muitos passos ReAct pendentes.")
            req_id = secrets.token_hex(16)
            request = {"thought": masked_thought, "action": clean_action}
            sig = _digest({"id": req_id, "request": request})
            iteration = len(self.history) + 1
            self._pending[req_id] = {
                "request": request,
                "hash": sig,
                "expires": self._mono() + REVIEW_TTL,
            }
            return {
                "request_id": req_id,
                "payload_hash": sig,
                "iteration": iteration,
                "expires_in": REVIEW_TTL,
                "preview": {
                    "thought": masked_thought,
                    "action": clean_action,
                    "requires_confirmation": True,
                },
            }

    def confirm_step(self, request_id: str, payload_hash: str, *, executor=None) -> dict:
        if not isinstance(request_id, str) or not isinstance(payload_hash, str):
            raise ReactCodeActError("Token de confirmação ReAct inválido.")
        with self._lock:
            self._expire()
            entry = self._pending.get(request_id)
            if entry is None or not secrets.compare_digest(entry["hash"], payload_hash):
                raise ReactCodeActError("Passo ReAct expirado, inválido ou já confirmado.")
            self._pending.pop(request_id, None)
            if len(self.history) >= self.max_iterations:
                raise ReactCodeActError(f"Teto de {self.max_iterations} iterações ReAct atingido.")
            req = entry["request"]
            raw_obs = (
                executor(deepcopy(req["action"]))
                if executor is not None
                else f"Ação {req['action']['tool']} confirmada (modo seco)."
            )
            obs_text, _ = mask_secrets(str(raw_obs)[:2000], include_pii=False)
            record = {
                "iteration": len(self.history) + 1,
                "thought": req["thought"],
                "action": deepcopy(req["action"]),
                "observation": obs_text,
            }
            self.history.append(record)
            return deepcopy(record)


class CodeActSandbox:
    """Executa Python proposto exclusivamente no Windows Sandbox após confirmação."""

    def __init__(
        self,
        data_dir: Path,
        *,
        sandbox_runner=None,
        platform: str = sys.platform,
        system_root: str | Path | None = None,
        mono=time.monotonic,
    ) -> None:
        self.data_dir = Path(data_dir)
        if not self.data_dir.is_absolute():
            raise ReactCodeActError("Pasta do CodeAct deve ser absoluta.")
        self._sandbox_runner = sandbox_runner
        self._platform = platform
        self._system_root = system_root
        self._mono = mono
        self._lock = RLock()
        self._pending: dict[str, dict] = {}

    def _expire(self) -> None:
        now = self._mono()
        self._pending = {k: v for k, v in self._pending.items() if v["expires"] > now}

    def prepare_code(
        self, code: str, *, purpose: str = "", timeout_seconds: int = 60
    ) -> dict:
        if not isinstance(code, str) or not code.strip() or "\0" in code:
            raise ReactCodeActError("Código Python inválido ou vazio.")
        if len(code.encode("utf-8")) > MAX_CODE_BYTES:
            raise ReactCodeActError(f"Código Python excede {MAX_CODE_BYTES} bytes.")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, int)
            or not 1 <= timeout_seconds <= 180
        ):
            raise ReactCodeActError("timeout_seconds deve ficar entre 1 e 180.")
        clean_purpose, _ = mask_secrets(str(purpose or "").strip()[:300], include_pii=False)
        masked_preview, _ = mask_secrets(code, include_pii=False)

        with self._lock:
            self._expire()
            if len(self._pending) >= MAX_PENDING:
                raise ReactCodeActError("Muitas execuções CodeAct pendentes.")
            req_id = secrets.token_hex(16)
            request = {
                "code": code,
                "purpose": clean_purpose,
                "timeout_seconds": timeout_seconds,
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
                    "purpose": clean_purpose,
                    "code_preview": masked_preview[:2000],
                    "timeout_seconds": timeout_seconds,
                    "sandbox_only": True,
                    "networking": "Disable",
                },
            }

    def confirm_run(self, request_id: str, payload_hash: str) -> dict:
        """Executa somente via Windows Sandbox (ou runner de teste); nunca no host."""
        if not isinstance(request_id, str) or not isinstance(payload_hash, str):
            raise ReactCodeActError("Token de confirmação CodeAct inválido.")
        with self._lock:
            self._expire()
            entry = self._pending.get(request_id)
            if entry is None or not secrets.compare_digest(entry["hash"], payload_hash):
                raise ReactCodeActError("Execução CodeAct expirada, inválida ou já consumida.")
            self._pending.pop(request_id, None)
            req = entry["request"]

        wsb_xml = build_codeact_wsb(
            Path(sys.executable).parent,
            self.data_dir / "codeact-in",
            self.data_dir / "codeact-out",
        )
        if self._sandbox_runner is not None:
            output = self._sandbox_runner(req["code"], wsb_xml, req["timeout_seconds"])
            return {
                "executed_in_sandbox": True,
                "output": str(output)[:4000],
                "wsb_xml_preview": wsb_xml,
            }

        if not plugin_vm.available(platform=self._platform, system_root=self._system_root):
            raise ReactCodeActError(
                "Windows Sandbox indisponível; CodeAct nunca executa Python direto no host."
            )

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            in_dir, out_dir = base / "in", base / "out"
            in_dir.mkdir()
            out_dir.mkdir()
            (in_dir / "script.py").write_text(req["code"], encoding="utf-8")
            wsb_file = base / "codeact.wsb"
            wsb_file.write_text(
                build_codeact_wsb(Path(sys.executable).parent, in_dir, out_dir),
                encoding="utf-8",
            )
            subprocess.run(
                [str(plugin_vm.sandbox_executable(self._system_root)), str(wsb_file)],
                timeout=req["timeout_seconds"],
                shell=False,
                check=True,
            )
            res = out_dir / "result.txt"
            output = res.read_text(encoding="utf-8", errors="replace") if res.is_file() else ""
            return {
                "executed_in_sandbox": True,
                "output": output[:4000],
                "wsb_xml_preview": wsb_xml,
            }
