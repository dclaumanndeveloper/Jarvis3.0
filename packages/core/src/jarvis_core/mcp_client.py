"""Bounded, synchronous MCP stdio client. Servers run as the current OS user."""

from __future__ import annotations

import json
import math
import os
import queue
import signal
import subprocess
import threading
import time

MAX_MESSAGE = 1024 * 1024


class MCPError(RuntimeError):
    """Protocol, transport or server failure (never automatically retried)."""


def validate_servers(raw: str) -> dict:
    """Only argv-based local servers; credentials are referenced by env name."""
    servers = json.loads(raw)
    if not isinstance(servers, dict) or len(servers) > 20:
        raise ValueError("MCP: informe um objeto com até 20 servidores.")
    for name, spec in servers.items():
        if not isinstance(name, str) or not name.isidentifier() or not isinstance(spec, dict):
            raise ValueError("MCP: nome ou configuração inválida.")
        if set(spec) - {"command", "args", "env_names"}:
            raise ValueError("MCP: use apenas command, args e env_names.")
        command = spec.get("command")
        if not isinstance(command, str) or not command.strip() or any(c in command for c in "\x00\n\r"):
            raise ValueError("MCP: executável inválido.")
        for key in ("args", "env_names"):
            items = spec.get(key, [])
            if not isinstance(items, list) or not all(isinstance(v, str) and "\x00" not in v for v in items):
                raise ValueError(f"MCP: {key} deve ser uma lista de textos.")
        if any(not v.isidentifier() for v in spec.get("env_names", [])):
            raise ValueError("MCP: nome de variável inválido.")
    return servers


class StdioMCPClient:
    """One serialized session; closes on timeout so late replies cannot be reused."""

    def __init__(self, spec: dict, timeout: float = 20, cancel_event=None, terminate_tree=False, cwd=None):
        if not math.isfinite(timeout) or not 0 < timeout <= 300:
            raise ValueError("MCP: timeout deve estar entre 0 e 300 segundos.")
        self.cwd = cwd
        self.cancel_event = cancel_event
        self.terminate_tree = terminate_tree
        self.spec = spec
        self.timeout = timeout
        self._process = None
        self._responses = queue.Queue(maxsize=64)
        self._lock = threading.RLock()
        self._next_id = 0

    def _read(self, process, responses):
        try:
            pending = bytearray()
            while True:
                chunk = process.stdout.read(4096)
                if not chunk:
                    raise MCPError("MCP: servidor encerrou a conexão.")
                pending.extend(chunk)
                while b"\n" in pending:
                    stop = pending.index(b"\n") + 1
                    if stop > MAX_MESSAGE:
                        raise MCPError("MCP: mensagem excede o limite.")
                    line = bytes(pending[:stop])
                    del pending[:stop]
                    message = json.loads(line)
                    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
                        raise MCPError("MCP: mensagem inválida.")
                    responses.put_nowait(message)
                if len(pending) > MAX_MESSAGE:
                    raise MCPError("MCP: mensagem excede o limite.")
        except (ValueError, OSError, MCPError, queue.Full) as exc:
            try:
                responses.put_nowait(MCPError(str(exc)))
            except queue.Full:
                pass

    def _check_cancel(self):
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise MCPError("MCP: chamada cancelada; confira possíveis efeitos.")

    def _send(self, message):
        self._check_cancel()
        data = (json.dumps({"jsonrpc": "2.0", **message}) + "\n").encode()
        if len(data) > MAX_MESSAGE:
            raise MCPError("MCP: pedido excede o limite.")
        stream = self._process.stdin
        finished = threading.Event()
        errors = []

        def write():
            try:
                offset = 0
                while offset < len(data):
                    written = stream.write(data[offset:])
                    if not written: raise OSError("MCP: escrita interrompida.")
                    offset += written
                stream.flush()
            except (OSError, ValueError) as exc:
                errors.append(exc)
            finally:
                finished.set()

        threading.Thread(target=write, daemon=True).start()
        deadline = time.monotonic() + self.timeout
        while not finished.wait(0.1):
            self._check_cancel()
            if time.monotonic() >= deadline:
                raise MCPError("MCP: tempo limite ao enviar pedido.")
        if errors:
            raise MCPError("MCP: falha ao enviar pedido.") from errors[0]

    def start(self):
        self._check_cancel()
        with self._lock:
            if self._process is not None:
                return
            # Do not pass Jarvis cloud keys or Telegram tokens to child servers.
            safe = {"PATH", "SYSTEMROOT", "WINDIR", "HOME", "USERPROFILE", "TMP", "TEMP", "LANG"}
            env = {key: value for key, value in os.environ.items() if key in safe | set(self.spec.get("env_names", []))}
            try:
                self._process = subprocess.Popen(  # no shell; configured trusted executable
                    [self.spec["command"], *self.spec.get("args", [])],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    bufsize=0,
                    env=env,
                    cwd=self.cwd,
                    start_new_session=self.terminate_tree and os.name == "posix",
                )
                self._responses = queue.Queue(maxsize=64)
                threading.Thread(target=self._read, args=(self._process, self._responses), daemon=True).start()
                result = self.request(
                    "initialize",
                    {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "Jarvis3.0", "version": "1.0"},
                    },
                )
                if result.get("protocolVersion") != "2024-11-05":
                    raise MCPError("MCP: versão do protocolo incompatível.")
                self._send({"method": "notifications/initialized"})
            except Exception:
                self.close()
                raise

    def request(self, method: str, params: dict):
        with self._lock:
            if self._process is None:
                raise MCPError("MCP: cliente desconectado.")
            self._next_id += 1
            request_id = self._next_id
            deadline = time.monotonic() + self.timeout
            try:
                self._send({"id": request_id, "method": method, "params": params})
                while True:
                    self._check_cancel()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise MCPError("MCP: tempo limite excedido.")
                    try:
                        message = self._responses.get(timeout=min(remaining, 0.1))
                    except queue.Empty:
                        continue
                    if isinstance(message, Exception):
                        raise message
                    if "method" in message:
                        if "id" in message:
                            # Sampling/elicitation are deliberately unsupported.
                            self._send(
                                {"id": message["id"], "error": {"code": -32601, "message": "Unsupported method"}}
                            )
                        continue
                    if message.get("id") != request_id:
                        raise MCPError("MCP: resposta com identificador inesperado.")
                    if "error" in message:
                        raise MCPError("MCP: servidor retornou erro.")
                    result = message.get("result")
                    if not isinstance(result, dict):
                        raise MCPError("MCP: resultado inválido.")
                    return result
            except Exception:
                self.close()
                raise

    def list_tools(self):
        self.start()
        tools, seen, params = [], set(), {}
        for _ in range(100):
            result = self.request("tools/list", params)
            page = result.get("tools")
            if not isinstance(page, list) or not all(
                isinstance(t, dict) and isinstance(t.get("name"), str) for t in page
            ):
                raise MCPError("MCP: lista de ferramentas inválida.")
            tools.extend(page)
            if len(tools) > 1000:
                raise MCPError("MCP: limite de ferramentas excedido.")
            cursor = result.get("nextCursor")
            if cursor is None:
                return tools
            if not isinstance(cursor, str) or cursor in seen:
                raise MCPError("MCP: paginação inválida.")
            seen.add(cursor)
            params = {"cursor": cursor}
        raise MCPError("MCP: limite de páginas excedido.")

    def close(self):
        with self._lock:
            process, self._process = self._process, None
            if process is None:
                return
            # Browser servers spawn Chromium: own a process group on POSIX.
            if self.terminate_tree and os.name == "nt" and process.poll() is None:
                # Fixed Windows system command; never a configured shell or server argument.
                from pathlib import Path
                system_root = Path(os.environ.get("SYSTEMROOT", r"C:\Windows"))
                taskkill = system_root / "System32" / "taskkill.exe"
                if system_root.is_absolute() and taskkill.is_file():
                    subprocess.run([str(taskkill), "/PID", str(process.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
            if self.terminate_tree and os.name == "posix":
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=1)
            if self.terminate_tree and os.name == "posix":
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            for stream in (process.stdin, process.stdout):
                stream.close()

