"""Start and stop one local llama.cpp ``llama-server`` that the user chose to run.

Starting is a reviewed, single-use effect. The review shows the exact command, the SHA-256 of the
executable and of the model; confirming re-checks both and starts the process without a shell, on
``127.0.0.1`` only, with a minimal environment. The server counts as ready only after it answers
``GET /v1/models`` with the expected model name while the process is still alive. Stopping a process
this module started needs no approval: it only reduces risk, and the event is audited.

Nothing starts by itself: not at launch, not after a crash, not after a project switch. The Jarvis
does not download, install or search for the executable, and it never ends a process it did not
start in this session (a record of a previous one is shown as a warning only).
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

from .receipts import EffectState, ExecutionReceipt

PIDFILE = "llama-server.pid.json"
REVIEW_TTL = 300
MAX_PENDING = 3
MAX_BINARY = 1 << 30
LOG_LINES = 200
LOG_SHOWN = 50
DEFAULTS = {"port": 8080, "context": 4096}
LIMITS = {
    "port": (1024, 65535),
    "threads": (1, 256),
    "context": (512, 131072),
    "gpu_layers": (0, 999),
}
ENV_KEEP = (
    "PATH",
    "SystemRoot",
    "SYSTEMROOT",
    "COMSPEC",
    "PATHEXT",
    "TEMP",
    "TMP",
    "TMPDIR",
    "LANG",
    "HOME",
    "USERPROFILE",
    "LD_LIBRARY_PATH",
    "DYLD_LIBRARY_PATH",
    "CUDA_VISIBLE_DEVICES",
    "HIP_VISIBLE_DEVICES",
    "NVIDIA_VISIBLE_DEVICES",
)
FIELDS = {"binary", "model", "port", "threads", "context", "gpu_layers"}


class ServerError(ValueError):
    """Safe, user-facing message."""


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def alias_for(name):
    """The model name the server will report, derived from the file name (safe characters only)."""
    return re.sub(r"[^A-Za-z0-9._-]", "-", name[: -len(".gguf")])[:64] or "modelo"


def port_is_free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def pid_alive(pid):
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return bool(ok) and code.value == 259
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def probe_ready(port, alias):
    """True when the loopback server lists the expected model."""
    try:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            connection.request("GET", "/v1/models", headers={"Accept": "application/json"})
            response = connection.getresponse()
            if response.status != 200:
                return False
            data = json.loads(response.read(65536))
        finally:
            connection.close()
        items = data.get("data") if isinstance(data, dict) else None
        return isinstance(items, list) and any(
            isinstance(item, dict) and item.get("id") == alias for item in items
        )
    except (OSError, ValueError, RecursionError, http.client.HTTPException):
        return False


class Managed:
    """The started process: its pid, its output, ``poll`` and how to signal its whole group."""

    def __init__(self, popen):
        self._popen, self.pid, self.stdout = popen, popen.pid, popen.stdout

    def poll(self):
        return self._popen.poll()

    def signal(self, hard):
        try:
            if sys.platform != "win32":
                os.killpg(self._popen.pid, signal.SIGKILL if hard else signal.SIGTERM)
            elif hard:
                self._popen.kill()
            else:
                self._popen.terminate()
        except OSError:
            pass


def default_spawn(argv, cwd, env):
    options = (
        {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
        if sys.platform == "win32"
        else {"start_new_session": True}
    )
    popen = subprocess.Popen(  # noqa: S603 - argv list, no shell, reviewed by the user
        argv,
        cwd=cwd,
        env=env,
        shell=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        close_fds=True,
        **options,
    )
    return Managed(popen)


def _clean_line(raw):
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
    return "".join(c for c in text.rstrip("\r\n") if c.isprintable() or c == "\t")[:300]


class LlamaServer:
    """Executor for capability ``llama_server``: one reviewed start, one-click stop, one server."""

    def __init__(
        self,
        data_dir,
        *,
        models,
        clock=time.monotonic,
        sleep=time.sleep,
        now=time.time,
        spawn=default_spawn,
        probe=probe_ready,
        alive=pid_alive,
        free_port=port_is_free,
        ready_timeout=120.0,
        grace=5.0,
        poll=0.5,
    ):
        data_dir = Path(data_dir)
        if not data_dir.is_absolute():
            raise ValueError("Pasta de dados deve ser absoluta.")
        self.root, self._models = data_dir, models
        self._clock, self._sleep, self._now = clock, sleep, now
        self._spawn, self._probe, self._alive, self._free_port = spawn, probe, alive, free_port
        self._ready_timeout, self._grace, self._poll = ready_timeout, grace, poll
        self._lock = threading.RLock()
        self._pending, self._receipts, self._log = {}, deque(), deque(maxlen=LOG_LINES)
        self._state, self._message, self._info = "stopped", "", {}
        self._proc, self._supervisor, self._stopping, self._closed = (
            None,
            None,
            threading.Event(),
            False,
        )
        self._orphan = self._read_orphan()

    # --- reading -----------------------------------------------------------------

    @property
    def _pidfile(self):
        return self.root / PIDFILE

    def _read_orphan(self):
        """A record left by a previous session whose process still seems alive, or None."""
        path = self._pidfile
        try:
            if path.is_symlink() or path.stat().st_size > 4096:
                return None
            data = json.loads(path.read_text(encoding="utf-8"))
            pid, port = data["pid"], data["port"]
            if type(pid) is not int or type(port) is not int or pid <= 0 or not 1 <= port <= 65535:
                raise ValueError("registro inválido")
            if self._alive(pid):
                return {"pid": pid, "port": port, "model": str(data.get("model", ""))[:120]}
            path.unlink(missing_ok=True)
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            pass
        return None

    def status(self):
        with self._lock:
            models = [
                {"name": item["name"], "size": item["size"]}
                for item in self._models.status()["models"]
                if item["sha256"]
            ]
            running = self._state in ("starting", "ready")
            return {
                "state": self._state,
                "message": self._message,
                "pid": self._info.get("pid") if running else None,
                "port": self._info.get("port") if running else None,
                "model": self._info.get("model") if running else None,
                "alias": self._info.get("alias") if running else None,
                "url": f"http://127.0.0.1:{self._info['port']}" if self._state == "ready" else None,
                "started_at": self._info.get("started_at"),
                "log": list(self._log)[-LOG_SHOWN:],
                "models": models,
                "defaults": {**DEFAULTS, "threads": min(4, os.cpu_count() or 1)},
                "limits": {key: list(value) for key, value in LIMITS.items()},
                "orphan": self._orphan,
                "notice": (
                    "O llama-server lê o arquivo do modelo em código nativo, com as "
                    "permissões do seu "
                    "usuário. Use só binário e modelo de origem que você confia; o Jarvis mostra o "
                    "SHA-256 de ambos antes de iniciar e não consegue isolar o processo."
                ),
            }

    # --- review ------------------------------------------------------------------

    def _expire(self):
        now = self._clock()
        self._pending = {key: item for key, item in self._pending.items() if item["expires"] > now}

    @staticmethod
    def _int(payload, key, default):
        value = payload.get(key)
        if value in (None, ""):
            return default
        low, high = LIMITS[key]
        if type(value) is not int or not low <= value <= high:
            raise ServerError(f"{key}: informe um número inteiro de {low} a {high}.")
        return value

    def _binary(self, value):
        if not isinstance(value, str) or not value.strip() or len(value) > 1024 or "\0" in value:
            raise ServerError("Informe o caminho completo do llama-server.")
        path = Path(value.strip())
        if not path.is_absolute():
            raise ServerError("Use o caminho completo (absoluto) do llama-server.")
        try:
            real = path.resolve(strict=True)
            if not real.is_file():
                raise ServerError("O llama-server não é um arquivo.")
            size = real.stat().st_size
            if sys.platform == "win32":
                if real.suffix.casefold() != ".exe":
                    raise ServerError("No Windows o llama-server precisa ser um arquivo .exe.")
            elif not os.access(real, os.X_OK):
                raise ServerError("O arquivo não tem permissão de execução.")
        except OSError:
            raise ServerError("Não foi possível acessar o llama-server.") from None
        if not real.name.casefold().startswith("llama-server"):
            raise ServerError(
                "Só programas chamados llama-server (ou llama-server.exe) são aceitos."
            )
        if not 1 <= size <= MAX_BINARY:
            raise ServerError("Tamanho do programa fora do aceito.")
        return real, size

    def _command(self, binary, model_path, alias, port, context, threads, gpu_layers):
        argv = [
            str(binary),
            "-m",
            str(model_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "-c",
            str(context),
            "-t",
            str(threads),
            "--alias",
            alias,
        ]
        if gpu_layers is not None:
            argv += ["-ngl", str(gpu_layers)]
        return argv

    def _model(self, name):
        found = self._models.find(name) if isinstance(name, str) else None
        if found is None or not found["sha256"]:
            raise ServerError("Escolha um modelo da lista, com SHA-256 registrado.")
        return found

    def prepare(self, action, payload):
        if action != "start" or not isinstance(payload, dict):
            raise ServerError("Ação inválida.")
        payload = {k: v for k, v in payload.items() if k not in ("action", "project_id")}
        if not set(payload) <= FIELDS or not {"binary", "model"} <= set(payload):
            raise ServerError("Campos inesperados ou ausentes.")
        with self._lock:
            self._expire()
            if len(self._pending) >= MAX_PENDING:
                raise ServerError("Descarte as revisões anteriores antes de preparar outra.")
            if self._state in ("starting", "ready", "stopping"):
                raise ServerError(
                    "Já há um servidor iniciado pelo Jarvis; pare-o antes de iniciar outro."
                )
            binary, size = self._binary(payload["binary"])
            model = self._model(payload["model"])
            port = self._int(payload, "port", DEFAULTS["port"])
            threads = self._int(payload, "threads", min(4, os.cpu_count() or 1))
            context = self._int(payload, "context", DEFAULTS["context"])
            gpu = self._int(payload, "gpu_layers", None)
            if not self._free_port(port):
                raise ServerError(f"A porta {port} já está em uso neste computador.")
            binary_sha = file_sha256(binary)
            alias = alias_for(model["name"])
            argv = self._command(binary, model["path"], alias, port, context, threads, gpu)
            request = {
                "kind": "start",
                "binary": str(binary),
                "binary_sha256": binary_sha,
                "model": model["name"],
                "model_sha256": model["sha256"],
                "model_size": model["size"],
                "port": port,
                "threads": threads,
                "context": context,
                "gpu_layers": gpu,
                "alias": alias,
            }
            request_id = secrets.token_hex(16)
            signature = _digest({"id": request_id, "request": request})
            self._pending[request_id] = {
                "request": request,
                "hash": signature,
                "expires": self._clock() + REVIEW_TTL,
            }
            return {
                "request_id": request_id,
                "payload_hash": signature,
                "expires_in": REVIEW_TTL,
                "preview": {
                    "kind": "start",
                    "command": argv,
                    "binary": str(binary),
                    "binary_size": size,
                    "binary_sha256": binary_sha,
                    "model": model["name"],
                    "model_size": model["size"],
                    "model_sha256": model["sha256"],
                    "alias": alias,
                    "url": f"http://127.0.0.1:{port}",
                    "port": port,
                    "threads": threads,
                    "context": context,
                    "gpu_layers": gpu,
                    "effect": (
                        "Inicia o programa acima neste computador, sem shell, só em "
                        "127.0.0.1, com um "
                        "ambiente reduzido e sem argumentos além dos mostrados. O "
                        "processo usa memória, "
                        "CPU e, se você pediu, GPU enquanto estiver ativo. Só é dado "
                        "como pronto quando "
                        "responder em /v1/models com o modelo esperado; se não ficar pronto em "
                        f"{int(self._ready_timeout)} s, o Jarvis o encerra. Nada inicia "
                        f"sozinho, não há "
                        "reinício automático, e fechar o aplicativo encerra o servidor."
                    ),
                },
            }

    def _draft(self, parameters):
        self._expire()
        item = self._pending.get(parameters.get("request_id"))
        if (
            not item
            or item["hash"] != parameters.get("payload_hash")
            or item["hash"] != _digest({"id": parameters["request_id"], "request": item["request"]})
        ):
            raise ValueError("Revisão expirada, descartada ou alterada.")
        return item

    def action(self, parameters):
        with self._lock:
            self._draft(parameters)
        return "start"

    def summary(self, parameters):
        with self._lock:
            request = self._draft(parameters)["request"]
        return (
            f"llama-server: iniciar «{request['model']}» em 127.0.0.1:{request['port']} "
            f"(programa {Path(request['binary']).name}, SHA-256 {request['binary_sha256'][:12]}…)."
        )

    def discard(self):
        """Drop the reviews. A server that is already running keeps running: stop it explicitly."""
        with self._lock:
            self._pending.clear()

    reset = discard

    def drain_audit(self, callback):
        with self._lock:
            while self._receipts:
                callback(*self._receipts[0])
                self._receipts.popleft()

    def forget_orphan(self, _=None):
        """Drop the warning about a previous session. It never ends any process."""
        with self._lock:
            self._orphan = None
            try:
                self._pidfile.unlink(missing_ok=True)
            except OSError:
                pass
        return {"message": "Aviso esquecido. Nenhum processo foi encerrado."}

    # --- start -------------------------------------------------------------------

    def __call__(self, proposal):
        skipped = {"execution_skipped": True}
        try:
            if proposal.capability != "llama_server" or proposal.action != "start":
                raise ValueError("Ação inválida.")
            with self._lock:
                request = self._draft(proposal.parameters)["request"]
                if self._closed or self._state in ("starting", "ready", "stopping"):
                    raise ValueError("Já há um servidor iniciado pelo Jarvis; nada foi iniciado.")
                self._pending.pop(proposal.parameters["request_id"])
                binary, _ = self._binary(request["binary"])
                if file_sha256(binary) != request["binary_sha256"]:
                    raise ValueError("O programa mudou depois da revisão; nada foi iniciado.")
                model = self._model(request["model"])
                if (model["sha256"], model["size"]) != (
                    request["model_sha256"],
                    request["model_size"],
                ):
                    raise ValueError("O modelo mudou depois da revisão; nada foi iniciado.")
                if not self._free_port(request["port"]):
                    raise ValueError(
                        f"A porta {request['port']} passou a estar em uso; nada foi iniciado."
                    )
                argv = self._command(
                    binary,
                    model["path"],
                    request["alias"],
                    request["port"],
                    request["context"],
                    request["threads"],
                    request["gpu_layers"],
                )
                env = {key: os.environ[key] for key in ENV_KEEP if key in os.environ}
                try:
                    process = self._spawn(argv, str(self._models.dir), env)
                except (OSError, ValueError):
                    raise ValueError(
                        "Não foi possível iniciar o programa; nada ficou em execução."
                    ) from None
                self._begin(process, request)
        except (ValueError, TypeError, KeyError, OSError) as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        return ExecutionReceipt(
            EffectState.DISPATCHED,
            "Processo iniciado; ainda não é resultado confirmado. O servidor só conta como pronto "
            "quando responder com o modelo esperado.",
            {},
        )

    def _begin(self, process, request):
        self._proc, self._log = process, deque(maxlen=LOG_LINES)
        self._stopping = threading.Event()
        self._state, self._message = "starting", "Carregando o modelo…"
        self._info = {
            "pid": process.pid,
            "port": request["port"],
            "model": request["model"],
            "alias": request["alias"],
            "started_at": self._now(),
        }
        self._orphan = None
        try:
            payload = {
                "version": 1,
                "pid": process.pid,
                "port": request["port"],
                "model": request["model"],
                "binary_sha256": request["binary_sha256"],
                "started": self._info["started_at"],
            }
            temporary = self._pidfile.with_suffix(".tmp")
            self.root.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(payload), encoding="utf-8")
            os.replace(temporary, self._pidfile)
        except OSError:
            pass  # the warning about an orphan is best effort; the server itself is unaffected
        threading.Thread(
            target=self._drain, args=(process,), daemon=True, name="jarvis-llama-log"
        ).start()
        self._supervisor = threading.Thread(
            target=self._watch,
            args=(process, dict(request), self._stopping),
            daemon=True,
            name="jarvis-llama-watch",
        )
        self._supervisor.start()

    def _drain(self, process):
        stream = getattr(process, "stdout", None)
        try:
            for raw in stream or ():
                line = _clean_line(raw)
                with self._lock:
                    if process is self._proc:
                        self._log.append(line)
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except (AttributeError, OSError, ValueError):
                pass

    def _tail(self):
        lines = [line for line in list(self._log)[-3:] if line.strip()]
        return (" Últimas linhas: " + " | ".join(lines)) if lines else ""

    def _watch(self, process, request, stopping):
        deadline, ready = self._clock() + self._ready_timeout, False
        while not stopping.is_set():
            code = process.poll()
            if code is not None:
                self._ended(process, code, ready, request)
                return
            if not ready and self._answers(request):
                ready = True
                with self._lock:
                    if stopping.is_set() or process is not self._proc:
                        return
                    self._state, self._message = "ready", "Servidor pronto."
                    message = (
                        f"llama-server pronto em http://127.0.0.1:{request['port']} com "
                        f"«{request['model']}» (PID {process.pid})."
                    )
                    self._receipts.append(
                        (
                            f"llama-server: iniciar {request['model']}",
                            ExecutionReceipt(
                                EffectState.CONFIRMED, message, {"state_verified": True}
                            ),
                        )
                    )
            elif not ready and self._clock() > deadline:
                self._terminate(process)
                with self._lock:
                    if process is self._proc:
                        self._finish_failed(
                            f"O servidor não ficou pronto em {int(self._ready_timeout)} s "
                            f"e foi encerrado.",
                            request,
                        )
                return
            self._sleep(self._poll)

    def _answers(self, request):
        """The readiness probe. An unexpected error means "not ready yet"; the watcher survives."""
        try:
            return bool(self._probe(request["port"], request["alias"]))
        except Exception:  # noqa: BLE001 - a broken probe must not leave the state stuck on "starting"
            return False

    def _ended(self, process, code, ready, request):
        with self._lock:
            if process is not self._proc or self._stopping.is_set():
                return
            if ready:
                text = f"O llama-server encerrou sozinho (código {code}).{self._tail()}"
                self._receipts.append(
                    (
                        f"llama-server: {request['model']} encerrou",
                        ExecutionReceipt(EffectState.FAILED, text, {}),
                    )
                )
                self._state, self._message = "failed", text
                self._forget_process()
            else:
                self._finish_failed(
                    f"O llama-server encerrou ao iniciar (código {code}).{self._tail()}", request
                )

    def _finish_failed(self, text, request):
        self._receipts.append(
            (
                f"llama-server: iniciar {request['model']}",
                ExecutionReceipt(EffectState.FAILED, text, {}),
            )
        )
        self._state, self._message = "failed", text
        self._forget_process()

    def _forget_process(self):
        self._proc = None
        try:
            self._pidfile.unlink(missing_ok=True)
        except OSError:
            pass

    # --- stop --------------------------------------------------------------------

    def _terminate(self, process):
        """Ask politely, wait ``grace`` seconds, then kill. True when the process is gone."""

        for hard, wait in ((False, self._grace), (True, 2.0)):
            if process.poll() is not None:
                return True
            process.signal(hard)
            limit = self._clock() + wait
            while self._clock() < limit:
                if process.poll() is not None:
                    return True
                self._sleep(0.05)
        return process.poll() is not None

    def stop(self, _=None):
        """End the server this module started. One click, no approval, audited."""
        with self._lock:
            process, supervisor = self._proc, self._supervisor
            if process is None or self._state not in ("starting", "ready"):
                return {"message": "Nenhum servidor iniciado pelo Jarvis em execução."}
            self._state, self._message = "stopping", "Encerrando…"
            self._stopping.set()
            info = dict(self._info)
        gone = self._terminate(process)
        if supervisor is not None and supervisor is not threading.current_thread():
            supervisor.join(timeout=2)
        with self._lock:
            if gone:
                self._state, self._message = "stopped", "Servidor encerrado."
                self._forget_process()
                receipt = ExecutionReceipt(
                    EffectState.CONFIRMED,
                    f"llama-server (PID {info['pid']}) encerrado.",
                    {"state_verified": True},
                )
            else:
                self._state, self._message = (
                    "failed",
                    "O processo não encerrou. Finalize-o pelo sistema.",
                )
                receipt = ExecutionReceipt(
                    EffectState.UNCERTAIN,
                    f"Não foi possível confirmar o encerramento do PID {info['pid']}. "
                    f"Finalize pelo sistema operacional.",
                    {},
                )
            self._receipts.append((f"llama-server: parar {info['model']}", receipt))
            return {"message": receipt.message}

    def close(self):
        with self._lock:
            self._closed = True
            self._pending.clear()
        self.stop()
