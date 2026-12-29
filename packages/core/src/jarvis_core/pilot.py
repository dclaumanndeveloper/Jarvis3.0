"""Pilot: mouse e tela no Windows, opt-in, uma sessão por vez.

Lê a árvore de acessibilidade da janela escolhida, move o mouse e digita só
depois da aprovação da sessão. Depois da aprovação o objetivo corre passo a
passo. Para com Esc duas vezes, movimento do mouse, botão Parar ou ociosidade.
Recusa campo de senha e pagamento, e nunca opera a janela do próprio Jarvis.
Fora do Windows o estado é indisponível.
"""

from __future__ import annotations

import json
import sys
import time
from threading import Event, RLock, Thread

from .receipts import EffectState, ExecutionReceipt

IDLE_S = 300
MOUSE_ABORT_PX = 40
ESC_WINDOW_S = 1.0
MAX_STEPS = 8
PASSWORD_MARKERS = ("password", "senha", "passwd", "pin")
PAY_MARKERS = ("pagar", "pay", "cartão", "cartao", "cvv", "comprar", "checkout")
RISK_MARKERS = ("enviar", "send", "apagar", "delete", "excluir", "instalar", "fechar", "submit")
JARVIS_MARKERS = ("jarvis",)
INPUT_KEYBOARD = 1
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_KEYUP = 0x0002


class PilotError(ValueError):
    """Sessão Pilot inválida, recusada ou indisponível."""


def _windows():
    return sys.platform == "win32"


def windows_input_layout():
    """Tipos da ABI do Windows, independentes do tamanho de long no host."""
    import ctypes

    ulong_ptr = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = (
            ("dx", ctypes.c_int32),
            ("dy", ctypes.c_int32),
            ("mouseData", ctypes.c_uint32),
            ("dwFlags", ctypes.c_uint32),
            ("time", ctypes.c_uint32),
            ("dwExtraInfo", ulong_ptr),
        )

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = (
            ("wVk", ctypes.c_uint16),
            ("wScan", ctypes.c_uint16),
            ("dwFlags", ctypes.c_uint32),
            ("time", ctypes.c_uint32),
            ("dwExtraInfo", ulong_ptr),
        )

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = (
            ("uMsg", ctypes.c_uint32),
            ("wParamL", ctypes.c_uint16),
            ("wParamH", ctypes.c_uint16),
        )

    class INPUTUNION(ctypes.Union):
        _fields_ = (("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT))

    class INPUT(ctypes.Structure):
        _fields_ = (("type", ctypes.c_uint32), ("union", INPUTUNION))

    return MOUSEINPUT, KEYBDINPUT, HARDWAREINPUT, INPUTUNION, INPUT


def windows_input_size() -> int:
    import ctypes

    return ctypes.sizeof(windows_input_layout()[-1])


def _is_jarvis_window(title: str, process: str = "") -> bool:
    blob = f"{title} {process}".casefold()
    return any(mark in blob for mark in JARVIS_MARKERS)


class PilotService:
    def __init__(self, data_dir, *, autonomy=None, backend=None, planner=None, clock=time.time):
        self.data_dir = data_dir
        self._autonomy = autonomy
        self._backend = backend or (WindowsPilotBackend() if _windows() else UnavailableBackend())
        self._planner = planner
        self._clock = clock
        self._lock = RLock()
        self._session = None
        self._watch_stop = Event()
        self._watch_thread = None
        self._run_thread = None

    def status(self) -> dict:
        with self._lock:
            session = None
            if self._session:
                session = {
                    "id": self._session["id"],
                    "goal": self._session["goal"],
                    "approved": self._session["approved"],
                    "stopped": self._session["stopped"],
                    "reason": self._session.get("reason", ""),
                    "window_id": self._session.get("window_id"),
                    "window_title": self._session.get("window_title", ""),
                    "running": bool(self._session.get("running")),
                    "steps": list(self._session.get("steps") or []),
                    "pending": self._session.get("pending"),
                }
            windows = []
            try:
                windows = self._backend.list_windows()
            except Exception:
                windows = []
            return {
                "available": _windows() or self._backend.available(),
                "windows_only": True,
                "off_by_default": True,
                "session": session,
                "windows": windows,
            }

    def propose(self, goal: str) -> dict:
        if not isinstance(goal, str) or not goal.strip():
            raise PilotError("Descreva o objetivo da sessão Pilot.")
        with self._lock:
            if self._session and not self._session["stopped"]:
                raise PilotError("Já existe uma sessão Pilot. Pare-a antes de abrir outra.")
            self._stop_watch()
            self._session = {
                "id": hex(int(self._clock() * 1000))[2:],
                "goal": goal.strip()[:400],
                "approved": False,
                "stopped": False,
                "reason": "",
                "started": float(self._clock()),
                "last": float(self._clock()),
                "origin": self._backend.cursor(),
                "esc_down": False,
                "esc_times": [],
                "receipts": [],
                "window_id": None,
                "window_title": "",
                "running": False,
                "steps": [],
                "pending": None,
                "owner_confirmed": False,
            }
            windows = self._backend.list_windows()
            return {
                "session_id": self._session["id"],
                "goal": self._session["goal"],
                "needs_approval": True,
                "windows": windows,
                "message": (
                    "Escolha a janela alvo e aprove a sessão antes do primeiro movimento."
                ),
            }

    def select_window(self, session_id: str, window_id) -> dict:
        with self._lock:
            session = self._require(session_id)
            if session["approved"]:
                raise PilotError("A janela só pode ser escolhida antes da aprovação.")
            chosen = self._window(window_id)
            session["window_id"] = chosen["id"]
            session["window_title"] = chosen["title"]
            return {
                "session_id": session_id,
                "window_id": chosen["id"],
                "window_title": chosen["title"],
            }

    def approve(self, session_id: str, window_id=None, *, start: bool = True) -> dict:
        with self._lock:
            session = self._require(session_id)
            if window_id is not None:
                chosen = self._window(window_id)
                session["window_id"] = chosen["id"]
                session["window_title"] = chosen["title"]
            if not session.get("window_id"):
                raise PilotError("Escolha a janela alvo antes de aprovar a sessão Pilot.")
            self._window(session["window_id"])
            session["approved"] = True
            session["last"] = float(self._clock())
            session["origin"] = self._backend.cursor()
            self._backend.focus(session["window_id"])
            self._start_watch()
        if start:
            self._start_run(session_id)
        return {"approved": True, "session_id": session_id, "started": bool(start)}

    def confirm_pending(self, session_id: str) -> dict:
        with self._lock:
            session = self._require(session_id)
            pending = session.get("pending")
            if not pending:
                raise PilotError("Não há ação Pilot pendente.")
            session["owner_confirmed"] = True
            session["pending"] = None
        try:
            result = self.act(session_id, pending["action"], pending.get("target") or {})
        except Exception:
            with self._lock:
                if self._session and self._session["id"] == session_id:
                    self._session["owner_confirmed"] = False
            raise
        resumed = not result.get("pending_confirmation")
        if resumed:
            self._start_run(session_id)
        return {**result, "resumed": resumed}

    def stop(self, reason: str = "parada") -> dict:
        with self._lock:
            if self._session:
                self._session["stopped"] = True
                self._session["running"] = False
                self._session["reason"] = str(reason)[:120]
                self._session["pending"] = None
            self._stop_watch()
            return self.status()

    def run(self, session_id: str) -> dict:
        """Executa o objetivo passo a passo depois da aprovação."""
        with self._lock:
            session = self._require(session_id)
            if not session["approved"]:
                raise PilotError("Aprove a sessão Pilot antes do primeiro movimento.")
            if session.get("running"):
                return self.status()
            session["running"] = True
        try:
            for _ in range(MAX_STEPS):
                with self._lock:
                    session = self._require(session_id)
                    if session.get("pending"):
                        break
                    self._guards(session)
                    goal = session["goal"]
                    history = list(session.get("steps") or [])
                    window_id = session["window_id"]
                self._backend.focus(window_id)
                tree = self._backend.tree(window_id)
                decision = self._decide(goal, tree, history)
                if decision.get("done"):
                    with self._lock:
                        if self._session and self._session["id"] == session_id:
                            self._session["reason"] = "objetivo"
                            self._session["running"] = False
                    break
                result = self.act(
                    session_id,
                    str(decision.get("action") or ""),
                    {
                        "name": decision.get("name"),
                        "role": decision.get("role"),
                        "text": decision.get("text"),
                    },
                )
                with self._lock:
                    if self._session and self._session["id"] == session_id:
                        self._session["steps"].append(
                            {
                                "action": decision.get("action"),
                                "name": decision.get("name"),
                                "result": result.get("message") or result.get("reason") or "",
                            }
                        )
                if result.get("pending_confirmation"):
                    break
            else:
                with self._lock:
                    if self._session and self._session["id"] == session_id:
                        self._session["reason"] = self._session.get("reason") or "teto_passos"
        except PilotError as exc:
            with self._lock:
                if self._session and self._session["id"] == session_id:
                    self._session["reason"] = str(exc)[:120]
                    self._session["stopped"] = True
        finally:
            with self._lock:
                if self._session and self._session["id"] == session_id:
                    self._session["running"] = False
        return self.status()

    def act(self, session_id: str, action: str, target: dict | None = None) -> dict:
        target = target if isinstance(target, dict) else {}
        with self._lock:
            session = self._require(session_id)
            self._guards(session)
            if not session["approved"]:
                raise PilotError("Aprove a sessão Pilot antes do primeiro movimento.")
            name = str(target.get("name") or "").strip()
            if not name:
                raise PilotError("Informe o nome do elemento. Nome vazio não escolhe o primeiro.")
            window_id = session.get("window_id")
            self._assert_target_window(window_id)
            node = self._backend.find(name, str(target.get("role") or ""), window_id)
            label = " ".join(
                str(node.get(key) or "") for key in ("name", "role", "value")
            ).casefold()
            if node.get("password") or any(mark in label for mark in PASSWORD_MARKERS):
                raise PilotError("Campo de senha recusado.")
            if any(mark in label for mark in PAY_MARKERS):
                raise PilotError("Campo ou botão de pagamento recusado.")
            risky = any(mark in label for mark in RISK_MARKERS)
            owner_ok = bool(session.get("owner_confirmed"))
            if risky and not owner_ok:
                pending = {
                    "action": action,
                    "target": {"name": node.get("name"), "role": node.get("role"),
                               "text": target.get("text")},
                    "reason": "Clique ou tecla com efeito externo pede confirmação.",
                }
                session["pending"] = pending
                return {
                    "pending_confirmation": True,
                    "reason": pending["reason"],
                    "target": {"name": node.get("name"), "role": node.get("role")},
                }
            session["owner_confirmed"] = False
            if action == "click":
                self._backend.click(node)
            elif action == "type":
                text = str(target.get("text") or "")
                if not text or len(text) > 200:
                    raise PilotError("Texto de digitação inválido.")
                self._backend.type_text(node, text)
            elif action == "move":
                self._backend.move(node)
            else:
                raise PilotError("Ação Pilot inválida.")
            session["origin"] = self._backend.cursor()
            session["last"] = float(self._clock())
            receipt = ExecutionReceipt(
                EffectState.DISPATCHED,
                f"Pilot {action} entregue; confira o efeito.",
                {"state_verified": False, "action": action},
            )
            session["receipts"].append(receipt.message)
            return {
                "state": str(receipt.state),
                "message": receipt.message,
                "target": {"name": node.get("name"), "role": node.get("role")},
            }

    def sample_escape(self) -> None:
        """Amostra Esc; o vigia chama isto em intervalo curto."""
        with self._lock:
            if not self._session or self._session["stopped"] or not self._session["approved"]:
                return
            self._note_escape(self._session)

    def _decide(self, goal, tree, history) -> dict:
        if self._planner is None:
            raise PilotError("Sem planejador, o Pilot não executa o objetivo.")
        decision = self._planner(goal, tree, history)
        if not isinstance(decision, dict):
            raise PilotError("Planejador Pilot devolveu decisão inválida.")
        return decision

    def _window(self, window_id) -> dict:
        wanted = str(window_id or "")
        for item in self._backend.list_windows():
            if str(item.get("id")) == wanted:
                if _is_jarvis_window(str(item.get("title") or ""), str(item.get("process") or "")):
                    raise PilotError("O Pilot não opera a janela do próprio Jarvis.")
                return item
        raise PilotError("Janela alvo ausente ou fechada.")

    def _assert_target_window(self, window_id) -> None:
        chosen = self._window(window_id)
        current = self._backend.foreground()
        if current and _is_jarvis_window(
            str(current.get("title") or ""), str(current.get("process") or "")
        ):
            raise PilotError("O Pilot não opera a janela do próprio Jarvis.")
        if current and str(current.get("id")) != str(chosen["id"]):
            self._backend.focus(chosen["id"])

    def _require(self, session_id: str) -> dict:
        if not self._session or self._session["id"] != session_id:
            raise PilotError("Sessão Pilot ausente.")
        if self._session["stopped"]:
            raise PilotError("Sessão Pilot parada.")
        return self._session

    def _guards(self, session: dict) -> None:
        if self._autonomy is not None:
            snap = self._autonomy.snapshot()
            if snap.get("enabled") is False:
                session["stopped"] = True
                session["reason"] = "autonomia_parada"
                raise PilotError("Autonomia parada; Pilot interrompido.")
        now = float(self._clock())
        if now - session["last"] > IDLE_S:
            session["stopped"] = True
            session["reason"] = "ocioso"
            raise PilotError("Sessão Pilot encerrada por ociosidade.")
        cursor = self._backend.cursor()
        origin = session.get("origin") or cursor
        if cursor and origin and session["approved"]:
            dx = abs(cursor[0] - origin[0])
            dy = abs(cursor[1] - origin[1])
            if dx + dy >= MOUSE_ABORT_PX and self._backend.owner_moved(origin, cursor):
                session["stopped"] = True
                session["reason"] = "mouse"
                raise PilotError("Pilot parado: o mouse se moveu.")
        self._note_escape(session)
        if session["stopped"]:
            raise PilotError("Pilot parado: Esc duas vezes.")

    def _note_escape(self, session: dict) -> None:
        pressed = bool(self._backend.escape_pressed())
        now = float(self._clock())
        if pressed and not session.get("esc_down"):
            recent = session.get("esc_times") or []
            times = [stamp for stamp in recent if now - stamp <= ESC_WINDOW_S]
            times.append(now)
            session["esc_times"] = times
            if len(times) >= 2:
                session["stopped"] = True
                session["reason"] = "esc"
        session["esc_down"] = pressed

    def _start_watch(self) -> None:
        self._stop_watch()
        self._watch_stop = Event()
        stop = self._watch_stop

        def loop():
            while not stop.wait(0.05):
                try:
                    self.sample_escape()
                except Exception:
                    return

        self._watch_thread = Thread(target=loop, name="jarvis-pilot-esc", daemon=True)
        self._watch_thread.start()

    def _stop_watch(self) -> None:
        self._watch_stop.set()
        self._watch_thread = None

    def _start_run(self, session_id: str) -> None:
        if self._run_thread is not None and self._run_thread.is_alive():
            return

        def loop():
            try:
                self.run(session_id)
            except PilotError:
                return

        self._run_thread = Thread(target=loop, name="jarvis-pilot-run", daemon=True)
        self._run_thread.start()


class UnavailableBackend:
    def available(self):
        return False

    def cursor(self):
        return (0, 0)

    def list_windows(self):
        return []

    def foreground(self):
        return None

    def focus(self, window_id):
        raise PilotError("Pilot disponível somente no Windows.")

    def tree(self, window_id=None):
        return []

    def find(self, name, role, window_id=None):
        raise PilotError("Pilot disponível somente no Windows.")

    def click(self, node):
        raise PilotError("Pilot disponível somente no Windows.")

    def type_text(self, node, text):
        raise PilotError("Pilot disponível somente no Windows.")

    def move(self, node):
        raise PilotError("Pilot disponível somente no Windows.")

    def escape_pressed(self):
        return False

    def owner_moved(self, origin, cursor):
        return False


class WindowsPilotBackend:
    """MSAA via oleacc e SendInput. Sem pacote extra e sem stub."""

    def available(self):
        return _windows()

    def cursor(self):
        import ctypes
        from ctypes import wintypes

        point = wintypes.POINT()
        if not ctypes.windll.user32.GetCursorPos(ctypes.byref(point)):
            raise PilotError("Não foi possível ler a posição do mouse.")
        return (int(point.x), int(point.y))

    def list_windows(self):
        return _list_windows()

    def foreground(self):
        import ctypes

        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd:
            return None
        return _window_info(hwnd)

    def focus(self, window_id):
        import ctypes

        hwnd = int(window_id)
        if not ctypes.windll.user32.IsWindow(hwnd):
            raise PilotError("Janela alvo ausente ou fechada.")
        ctypes.windll.user32.ShowWindow(hwnd, 9)
        if not ctypes.windll.user32.SetForegroundWindow(hwnd):
            raise PilotError("Não foi possível focar a janela alvo.")

    def tree(self, window_id=None):
        hwnd = int(window_id) if window_id else None
        return _accessible_tree(hwnd)

    def find(self, name, role, window_id=None):
        wanted = (name or "").strip().casefold()
        if not wanted:
            raise PilotError("Informe o nome do elemento. Nome vazio não escolhe o primeiro.")
        for node in self.tree(window_id):
            if wanted not in str(node.get("name") or "").casefold():
                continue
            if role and role.casefold() != str(node.get("role") or "").casefold():
                continue
            return node
        raise PilotError("Elemento não encontrado na árvore de acessibilidade.")

    def move(self, node):
        import ctypes

        x, y = int(node["x"]), int(node["y"])
        if not ctypes.windll.user32.SetCursorPos(x, y):
            raise PilotError("Não foi possível mover o mouse.")

    def click(self, node):
        self.move(node)
        _send_mouse(0x0002)
        _send_mouse(0x0004)

    def type_text(self, node, text):
        self.click(node)
        _send_unicode(text)

    def escape_pressed(self):
        import ctypes

        return bool(ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000)

    def owner_moved(self, origin, cursor):
        return abs(cursor[0] - origin[0]) + abs(cursor[1] - origin[1]) >= MOUSE_ABORT_PX


def _send_mouse(flags: int) -> None:
    import ctypes

    _mouse, _key, _hw, _union, INPUT = windows_input_layout()
    inp = INPUT()
    inp.type = 0
    inp.union.mi.dwFlags = flags
    sent = ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
    if sent != 1:
        raise PilotError("SendInput do mouse falhou.")


def _send_unicode(text: str) -> None:
    import ctypes

    _mouse, KEYBDINPUT, _hw, _union, INPUT = windows_input_layout()
    for char in text:
        for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
            inp = INPUT()
            inp.type = INPUT_KEYBOARD
            inp.union.ki = KEYBDINPUT(0, ord(char), flags, 0, 0)
            sent = ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
            if sent != 1:
                raise PilotError("SendInput do teclado falhou.")


def _window_info(hwnd) -> dict:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    title = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(wintypes.HWND(hwnd), title, 256)
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    process = _process_name(int(pid.value))
    return {
        "id": str(int(hwnd)),
        "title": title.value[:200],
        "process": process[:120],
    }


def _process_name(pid: int) -> str:
    import ctypes
    from ctypes import wintypes

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(260)
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1]
        return ""
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def _list_windows() -> list[dict]:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        info = _window_info(hwnd)
        if not info["title"].strip():
            return True
        if _is_jarvis_window(info["title"], info["process"]):
            return True
        found.append(info)
        return len(found) < 40

    user32.EnumWindows(callback, 0)
    return found


def _accessible_tree(hwnd=None) -> list[dict]:
    """Árvore MSAA da janela alvo, sem depender de pacote extra."""
    import ctypes
    from ctypes import byref, wintypes

    oleacc = ctypes.oledll.oleacc
    user32 = ctypes.windll.user32
    if not hwnd:
        hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return []
    info = _window_info(hwnd)
    if _is_jarvis_window(info["title"], info["process"]):
        raise PilotError("O Pilot não opera a janela do próprio Jarvis.")

    punk = ctypes.c_void_p()
    iid = (ctypes.c_byte * 16)(
        0xE0, 0x36, 0x87, 0x61, 0x3D, 0x3E, 0xCF, 0x11,
        0x81, 0x0C, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71,
    )
    try:
        oleacc.AccessibleObjectFromWindow(wintypes.HWND(hwnd), 0, byref(iid), byref(punk))
    except Exception as exc:
        raise PilotError("Árvore de acessibilidade indisponível.") from exc
    if not punk:
        raise PilotError("Árvore de acessibilidade indisponível.")
    nodes = []
    _walk_accessible(punk, nodes)
    if not nodes:
        raise PilotError("A janela alvo não expôs elementos de acessibilidade.")
    return nodes


def _walk_accessible(punk, nodes, depth=0) -> None:
    import ctypes
    from ctypes import HRESULT, byref, c_void_p

    if depth > 12 or len(nodes) >= 300 or not punk:
        return
    vtbl = ctypes.cast(punk, ctypes.POINTER(ctypes.POINTER(c_void_p))).contents
    child_self = _variant_i4(0)

    def method(index, restype, *argtypes):
        proto = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)
        return proto(vtbl[index])

    name = _bstr_prop(method, 10, punk, child_self)
    role = _role_prop(method, punk, child_self)
    state = _state_prop(method, punk, child_self)
    password = bool(state & 0x10) or "senha" in name.casefold() or "password" in name.casefold()
    left = ctypes.c_int32()
    top = ctypes.c_int32()
    width = ctypes.c_int32()
    height = ctypes.c_int32()
    try:
        hr = method(22, HRESULT, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                    ctypes.c_void_p, ctypes.c_void_p)(
            punk, byref(left), byref(top), byref(width), byref(height), byref(child_self)
        )
    except Exception:
        hr = -1
    if hr == 0 and name.strip():
        nodes.append(
            {
                "name": name[:200],
                "role": str(role)[:40],
                "password": password,
                "x": int(left.value + max(width.value, 1) / 2),
                "y": int(top.value + max(height.value, 1) / 2),
            }
        )
    count = ctypes.c_int32()
    try:
        if method(8, HRESULT, ctypes.POINTER(ctypes.c_int32))(punk, byref(count)) != 0:
            return
    except Exception:
        return
    for index in range(1, min(int(count.value), 80) + 1):
        child = _variant_i4(index)
        child_punk = c_void_p()
        try:
            hr = method(9, HRESULT, ctypes.c_void_p, ctypes.POINTER(c_void_p))(
                punk, byref(child), byref(child_punk)
            )
        except Exception:
            continue
        if hr == 0 and child_punk:
            _walk_accessible(child_punk, nodes, depth + 1)
            _release(child_punk)


def _variant_i4(value: int):
    import ctypes

    class VARIANT(ctypes.Structure):
        _fields_ = (
            ("vt", ctypes.c_uint16),
            ("wReserved1", ctypes.c_uint16),
            ("wReserved2", ctypes.c_uint16),
            ("wReserved3", ctypes.c_uint16),
            ("data", ctypes.c_uint64 * 2),
        )

    item = VARIANT()
    item.vt = 3
    item.data[0] = int(value) & 0xFFFFFFFF
    return item


def _bstr_prop(method, index, punk, child) -> str:
    import ctypes
    from ctypes import HRESULT, byref

    bstr = ctypes.c_void_p()
    try:
        hr = method(index, HRESULT, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
            punk, byref(child), byref(bstr)
        )
    except Exception:
        return ""
    if hr != 0 or not bstr:
        return ""
    text = ctypes.wstring_at(bstr)
    ctypes.oledll.oleaut32.SysFreeString(bstr)
    return text or ""


def _role_prop(method, punk, child) -> str:
    import ctypes
    from ctypes import HRESULT, byref

    role = _variant_i4(0)
    role.vt = 0
    try:
        hr = method(13, HRESULT, ctypes.c_void_p, ctypes.c_void_p)(punk, byref(child), byref(role))
    except Exception:
        return ""
    if hr != 0:
        return ""
    if role.vt == 3:
        return str(int(role.data[0] & 0xFFFFFFFF))
    if role.vt == 8 and role.data[0]:
        text = ctypes.wstring_at(role.data[0])
        ctypes.oledll.oleaut32.SysFreeString(role.data[0])
        return text
    return ""


def _state_prop(method, punk, child) -> int:
    import ctypes
    from ctypes import HRESULT, byref

    state = _variant_i4(0)
    state.vt = 0
    try:
        hr = method(14, HRESULT, ctypes.c_void_p, ctypes.c_void_p)(punk, byref(child), byref(state))
    except Exception:
        return 0
    if hr != 0 or state.vt != 3:
        return 0
    return int(state.data[0] & 0xFFFFFFFF)


def _release(punk) -> None:
    import ctypes
    from ctypes import c_void_p

    if not punk:
        return
    vtbl = ctypes.cast(punk, ctypes.POINTER(ctypes.POINTER(c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(ctypes.c_ulong, c_void_p)
    proto(vtbl[2])(punk)


def plan_from_model(infer, state, goal, tree, history) -> dict:
    """Pede ao modelo do modo agente o próximo passo, em JSON fechado."""
    slim = [
        {"name": item.get("name"), "role": item.get("role"), "password": item.get("password")}
        for item in (tree or [])[:40]
    ]
    messages = [
        {
            "role": "system",
            "content": (
                "Você conduz o Pilot. Responda só um JSON: "
                '{"done": true} ou {"action":"click|type|move","name":"...","role":"",'
                '"text":""}. Use um nome que exista na árvore. Não invente senha.'
            ),
        },
        {
            "role": "user",
            "content": json.dumps(
                {"goal": goal, "tree": slim, "history": history[-6:]},
                ensure_ascii=False,
            )[:3500],
        },
    ]
    tools = [
        {
            "type": "function",
            "function": {
                "name": "pilot_step",
                "description": "Próximo passo do Pilot.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "done": {"type": "boolean"},
                        "action": {"type": "string"},
                        "name": {"type": "string"},
                        "role": {"type": "string"},
                        "text": {"type": "string"},
                    },
                },
            },
        }
    ]
    result = infer(state, messages, tools)
    calls = result.get("tool_calls") or []
    if calls and isinstance(calls[0], dict) and isinstance(calls[0].get("arguments"), dict):
        return calls[0]["arguments"]
    text = str(result.get("content") or "").strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise PilotError("O modelo não devolveu o próximo passo do Pilot.")
    try:
        decision = json.loads(text[start : end + 1])
    except ValueError as exc:
        raise PilotError("O modelo não devolveu o próximo passo do Pilot.") from exc
    if not isinstance(decision, dict):
        raise PilotError("O modelo não devolveu o próximo passo do Pilot.")
    return decision
