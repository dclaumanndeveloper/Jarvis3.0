"""Time spent in each application, recorded only while the user has switched it on.

What is recorded: the **name of the program** that has the focus (for example ``chrome.exe``),
summed in seconds per day. What is never recorded: window titles, page or document names, paths,
content, keystrokes, screenshots or anything about what you do inside the program. Time with no
input for a while is not counted. Nothing leaves the computer and nothing is sent anywhere.

Turning it on is a reviewed, single-use effect that lasts for one session (at most ``MAX_HOURS``
hours); it never starts by itself, not at launch and not after a restart. Stopping is one click
and needs no approval. Erasing every record is a reviewed effect. Only Windows has a reader for
the focused program.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sys
import threading
import time
from collections import deque
from datetime import date, timedelta
from pathlib import Path

from .receipts import EffectState, ExecutionReceipt

FILE = "screen-time.json"
MAX_FILE = 512 * 1024
INTERVAL = 5.0
MAX_GAP = 15.0  # a late tick (sleep, stall) never credits more than this many seconds
IDLE_AFTER = 120.0
MAX_HOURS = 12
KEEP_DAYS = 90
MAX_APPS = 200
FLUSH_EVERY = 60.0
MAX_FAILURES = 5
REVIEW_TTL = 300
MAX_PENDING = 3
OTHER = "(outros)"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ +()\-]{0,63}")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


class ScreenTimeError(ValueError):
    """Safe, user-facing message."""


def app_name(path_or_name):
    """The program name from a process image path: no folders, bounded and printable."""
    if not isinstance(path_or_name, str):
        return OTHER
    name = re.split(r"[\\/]", path_or_name.strip())[-1].strip()
    return name if NAME.fullmatch(name) else OTHER


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def windows_foreground():
    """The program with the focus, or None without a window. Windows only; no title."""
    if sys.platform != "win32":
        raise ScreenTimeError("O tempo de tela só tem leitor no Windows.")
    import ctypes
    from ctypes import wintypes

    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    window = user32.GetForegroundWindow()
    if not window:
        return None
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
    handle = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return OTHER
    try:
        buffer, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        ok = kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size))
        return app_name(buffer.value) if ok else OTHER
    finally:
        kernel32.CloseHandle(handle)


def windows_idle_seconds():
    """Seconds since the last keyboard or mouse input (Windows only)."""
    if sys.platform != "win32":
        raise ScreenTimeError("O tempo de tela só tem leitor no Windows.")
    import ctypes
    from ctypes import wintypes

    class LastInput(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    info = LastInput(ctypes.sizeof(LastInput), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        raise ScreenTimeError("Não foi possível ler a ociosidade.")
    ticks = ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF
    return ((ticks - info.dwTime) & 0xFFFFFFFF) / 1000.0


class ScreenTime:
    """Executor for capability ``screen_time``: reviewed start and erase, one-click stop."""

    def __init__(
        self,
        data_dir,
        *,
        foreground=None,
        idle=None,
        clock=time.monotonic,
        today=date.today,
        interval=INTERVAL,
        flush_every=FLUSH_EVERY,
        max_seconds=MAX_HOURS * 3600,
    ):
        data_dir = Path(data_dir)
        if not data_dir.is_absolute():
            raise ValueError("Pasta de dados deve ser absoluta.")
        self.path = data_dir / FILE
        self._foreground = foreground or windows_foreground
        self._idle = idle or windows_idle_seconds
        self._supported = foreground is not None or sys.platform == "win32"
        self._clock, self._today, self._interval = clock, today, interval
        self._flush_every, self._max_seconds = flush_every, max_seconds
        self._lock = threading.RLock()
        self._pending, self._receipts = {}, deque()
        self._days, self._dirty = {}, False
        self._running, self._stop, self._thread = False, threading.Event(), None
        self._started_at, self._message = None, ""
        self._closed = False

    # --- storage ------------------------------------------------------------------

    def _load(self):
        """(days, problem). A damaged file is ignored and reported, never overwritten silently."""
        path = self.path
        if path.is_symlink():
            return {}, "O arquivo de tempo de tela é um link simbólico; está sendo ignorado."
        if not path.exists():
            return {}, ""
        try:
            if path.stat().st_size > MAX_FILE:
                raise ValueError
            data = json.loads(path.read_text(encoding="utf-8"))
            return self._validate(data), ""
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            return {}, (
                "O arquivo de tempo de tela está inválido e foi ignorado. Apague os registros para "
                "começar de novo."
            )

    @staticmethod
    def _validate(data):
        if not isinstance(data, dict) or set(data) != {"version", "days"} or data["version"] != 1:
            raise ValueError
        days = data["days"]
        if not isinstance(days, dict) or len(days) > KEEP_DAYS + 1:
            raise ValueError
        clean = {}
        for day, apps in days.items():
            if not isinstance(day, str) or not DAY.fullmatch(day) or not isinstance(apps, dict):
                raise ValueError
            date.fromisoformat(day)
            if len(apps) > MAX_APPS + 1:
                raise ValueError
            clean[day] = {}
            for name, seconds in apps.items():
                if (
                    not isinstance(name, str)
                    or (name != OTHER and not NAME.fullmatch(name))
                    or type(seconds) is not int
                    or not 0 <= seconds <= 86_400
                ):
                    raise ValueError
                clean[day][name] = seconds
        return clean

    def _write(self):
        """Atomic write with the retention rules; the caller holds the lock."""
        cutoff = (self._today() - timedelta(days=KEEP_DAYS)).isoformat()
        for day in [day for day in self._days if day < cutoff]:
            del self._days[day]
        for day, apps in self._days.items():
            if len(apps) > MAX_APPS:
                ranked = sorted(
                    (item for item in apps.items() if item[0] != OTHER), key=lambda i: -i[1]
                )
                kept = dict(ranked[: MAX_APPS - 1])
                kept[OTHER] = apps.get(OTHER, 0) + sum(
                    seconds for _, seconds in ranked[MAX_APPS - 1 :]
                )
                self._days[day] = kept
        payload = json.dumps({"version": 1, "days": self._days}, ensure_ascii=False, sort_keys=True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(FILE + ".tmp")
        temporary.write_text(payload, encoding="utf-8")
        os.replace(temporary, self.path)
        self._dirty = False

    # --- reading ------------------------------------------------------------------

    def status(self):
        with self._lock:
            days, problem = (self._days, "") if self._running else self._load()
            today = self._today().isoformat()
            ordered = sorted(days)[-14:]
            return {
                "supported": self._supported,
                "running": self._running,
                "message": self._message,
                "problem": problem,
                "started_at": self._started_at,
                "today": self._ranked(days.get(today, {})),
                "today_total": sum(days.get(today, {}).values()),
                "days": [{"day": day, "total": sum(days[day].values())} for day in ordered],
                "limits": {
                    "interval": self._interval,
                    "idle_after": IDLE_AFTER,
                    "max_hours": MAX_HOURS,
                    "keep_days": KEEP_DAYS,
                    "max_apps": MAX_APPS,
                },
                "recorded": {
                    "yes": "o nome do programa em foco e os segundos que ficou em foco, por dia",
                    "no": (
                        "títulos de janela, nomes de arquivos ou páginas, pastas, "
                        "conteúdo, teclas, "
                        "capturas de tela ou o que você faz dentro de cada programa"
                    ),
                },
            }

    @staticmethod
    def _ranked(apps, limit=20):
        rows = sorted(apps.items(), key=lambda item: (-item[1], item[0]))
        return [{"app": name, "seconds": seconds} for name, seconds in rows[:limit]]

    def report(self, day=None):
        """One day's totals (default today), read-only."""
        with self._lock:
            days = self._days if self._running else self._load()[0]
            key = day or self._today().isoformat()
            try:
                if not isinstance(key, str) or not DAY.fullmatch(key):
                    raise ValueError
                date.fromisoformat(key)
            except ValueError:
                raise ScreenTimeError("Dia inválido.") from None
            apps = days.get(key, {})
            return {"day": key, "total": sum(apps.values()), "apps": self._ranked(apps, 50)}

    # --- review -------------------------------------------------------------------

    def _expire(self):
        now = self._clock()
        self._pending = {key: item for key, item in self._pending.items() if item["expires"] > now}

    def prepare(self, action, payload):
        if action not in ("start", "erase") or not isinstance(payload, dict):
            raise ScreenTimeError("Ação inválida.")
        payload = {k: v for k, v in payload.items() if k not in ("action", "project_id")}
        if payload:
            raise ScreenTimeError("Campos inesperados.")
        with self._lock:
            self._expire()
            if len(self._pending) >= MAX_PENDING:
                raise ScreenTimeError("Descarte as revisões anteriores antes de preparar outra.")
            if action == "start":
                if not self._supported:
                    raise ScreenTimeError("O tempo de tela só funciona no Windows.")
                if self._running:
                    raise ScreenTimeError("O registro já está ligado.")
                _, problem = self._load()
                if problem:
                    raise ScreenTimeError(problem)
                request = {"kind": "start"}
                preview = {
                    "kind": "start",
                    "target": str(self.path),
                    "effect": (
                        "Liga o registro até você parar, no máximo "
                        f"{MAX_HOURS} horas nesta sessão. A cada {int(self._interval)} "
                        f"segundos anota qual "
                        "programa está em foco e soma o tempo, por dia, neste "
                        "computador. Não anota título "
                        "de janela, nome de arquivo ou página, pasta, conteúdo, teclas "
                        "nem capturas de tela, "
                        f"e não conta o tempo sem teclado ou mouse por mais de "
                        f"{int(IDLE_AFTER)} segundos. "
                        "Nada é enviado. Não inicia sozinho: depois de fechar o "
                        "aplicativo é preciso ligar de novo."
                    ),
                }
            else:
                days, problem = self._load()
                if not days and not problem and not self._days:
                    raise ScreenTimeError("Não há registros para apagar.")
                if self._running:
                    raise ScreenTimeError("Pare o registro antes de apagar.")
                request = {"kind": "erase"}
                preview = {
                    "kind": "erase",
                    "target": str(self.path),
                    "days": len(days),
                    "effect": (
                        "Apaga todos os registros de tempo de tela, de todos os dias. "
                        "Não vai para a lixeira "
                        "e não tem desfazer."
                    ),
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
                "preview": preview,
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
            return self._draft(parameters)["request"]["kind"]

    def summary(self, parameters):
        with self._lock:
            kind = self._draft(parameters)["request"]["kind"]
        if kind == "start":
            return "Tempo de tela: ligar o registro do programa em foco, por dia (máx. 12 h)."
        return "Tempo de tela: apagar todos os registros."

    def discard(self):
        """Drop the reviews. A registration that is already on keeps running: stop it explicitly."""
        with self._lock:
            self._pending.clear()

    reset = discard

    def drain_audit(self, callback):
        with self._lock:
            while self._receipts:
                callback(*self._receipts[0])
                self._receipts.popleft()

    # --- execution ----------------------------------------------------------------

    def __call__(self, proposal):
        skipped = {"execution_skipped": True}
        try:
            if proposal.capability != "screen_time" or proposal.action not in ("start", "erase"):
                raise ValueError("Ação inválida.")
            with self._lock:
                request = self._draft(proposal.parameters)["request"]
                if request["kind"] != proposal.action or self._closed:
                    raise ValueError("Revisão inválida.")
                self._pending.pop(proposal.parameters["request_id"])
                if request["kind"] == "start":
                    return self._start()
                return self._erase()
        except (ValueError, TypeError, KeyError, OSError) as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)

    def _start(self):
        if not self._supported:
            raise ValueError("O tempo de tela só funciona no Windows.")
        if self._running:
            raise ValueError("O registro já está ligado; nada foi alterado.")
        days, problem = self._load()
        if problem:
            raise ValueError(problem)
        try:
            self._foreground()  # fails now, not silently later, when there is no usable reader
        except ScreenTimeError:
            raise
        except Exception:  # noqa: BLE001 - native details must not reach the screen
            raise ValueError("Não foi possível ler o programa em foco neste computador.") from None
        self._days, self._dirty = days, False
        self._stop = threading.Event()
        self._running, self._started_at, self._message = True, time.time(), "Registrando."
        self._thread = threading.Thread(
            target=self._loop, args=(self._stop,), daemon=True, name="jarvis-screen-time"
        )
        try:
            self._thread.start()
        except Exception:
            self._running, self._thread = False, None
            raise
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            f"Registro ligado por até {MAX_HOURS} horas. Só o nome do programa em foco é anotado.",
            {"state_verified": True},
        )

    def _erase(self):
        if self._running:
            raise ValueError("Pare o registro antes de apagar; nada foi alterado.")
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "Não foi possível confirmar que os registros foram apagados. Confira "
                "antes de repetir.",
                {},
            )
        self._days, self._dirty = {}, False
        if not self.path.exists():
            return ExecutionReceipt(
                EffectState.CONFIRMED,
                "Registros de tempo de tela apagados.",
                {"state_verified": True},
            )
        return ExecutionReceipt(
            EffectState.UNCERTAIN,
            "O arquivo ainda existe depois de apagar. Confira antes de repetir.",
            {},
        )

    # --- the sampler --------------------------------------------------------------

    def _loop(self, stop):
        started = last = flushed = self._clock()
        failures = 0
        while not stop.wait(self._interval):
            now = self._clock()
            elapsed, last = min(now - last, MAX_GAP), now
            if now - started >= self._max_seconds:
                self._finish(
                    "O registro parou sozinho depois de "
                    f"{MAX_HOURS} horas. Ligue de novo se quiser continuar.",
                    stop,
                )
                return
            try:
                idle = self._idle()
                app = None if idle >= IDLE_AFTER else self._foreground()
                failures = 0
            except Exception:  # noqa: BLE001 - one bad read is skipped; repeated ones stop the registration
                failures += 1
                if failures >= MAX_FAILURES:
                    self._finish("O registro parou: não foi possível ler o programa em foco.", stop)
                    return
                continue
            if app is None:
                continue
            with self._lock:
                if stop.is_set():
                    return
                day = self._days.setdefault(self._today().isoformat(), {})
                name = app if app == OTHER or NAME.fullmatch(app) else OTHER
                day[name] = min(86_400, day.get(name, 0) + int(round(elapsed)))
                self._dirty = True
                if now - flushed >= self._flush_every:
                    self._flush()
                    flushed = now

    def _flush(self):
        try:
            self._write()
        except OSError:
            pass  # the next flush tries again; the numbers stay in memory meanwhile

    def _finish(self, message, stop):
        with self._lock:
            if stop.is_set() or not self._running:
                return
            self._flush()
            self._running, self._message = False, message
            self._receipts.append(
                (
                    "Tempo de tela: registro encerrado",
                    ExecutionReceipt(EffectState.CONFIRMED, message, {"state_verified": True}),
                )
            )

    def stop(self, _=None):
        """Stop the registration and save what was counted. One click, no approval, audited."""
        with self._lock:
            if not self._running:
                return {"message": "O registro não está ligado."}
            self._stop.set()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=self._interval + 2)
        with self._lock:
            self._running, self._message = False, "Registro parado."
            try:
                self._write()
                text, state = "Registro parado e salvo.", EffectState.CONFIRMED
            except OSError:
                text, state = (
                    "Registro parado, mas não foi possível confirmar a gravação dos números.",
                    EffectState.UNCERTAIN,
                )
            evidence = {"state_verified": True} if state is EffectState.CONFIRMED else {}
            self._receipts.append(
                ("Tempo de tela: parar o registro", ExecutionReceipt(state, text, evidence))
            )
            return {"message": text}

    def close(self):
        with self._lock:
            self._closed = True
            self._pending.clear()
        self.stop()
