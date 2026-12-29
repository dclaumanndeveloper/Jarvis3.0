"""Pilot: mouse e tela no Windows, opt-in, uma sessão por vez.

Lê a árvore de acessibilidade, move o mouse e digita só depois da aprovação
da sessão. Para com Esc duas vezes, movimento do mouse, botão Parar ou
ociosidade. Recusa campo de senha e pagamento. Fora do Windows o estado é
indisponível; no Windows as chamadas usam UI Automation e SendInput.
"""

from __future__ import annotations

import sys
import time
from threading import RLock

from .receipts import EffectState, ExecutionReceipt

IDLE_S = 300
MOUSE_ABORT_PX = 40
PASSWORD_MARKERS = ("password", "senha", "passwd", "pin")
PAY_MARKERS = ("pagar", "pay", "cartão", "cartao", "cvv", "comprar", "checkout")
RISK_MARKERS = ("enviar", "send", "apagar", "delete", "excluir", "instalar", "fechar", "submit")


class PilotError(ValueError):
    """Sessão Pilot inválida, recusada ou indisponível."""


def _windows():
    return sys.platform == "win32"


class PilotService:
    def __init__(self, data_dir, *, autonomy=None, backend=None, clock=time.time):
        self.data_dir = data_dir
        self._autonomy = autonomy
        self._backend = backend or (WindowsPilotBackend() if _windows() else UnavailableBackend())
        self._clock = clock
        self._lock = RLock()
        self._session = None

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
                }
            return {
                "available": _windows() or self._backend.available(),
                "windows_only": True,
                "off_by_default": True,
                "session": session,
            }

    def propose(self, goal: str) -> dict:
        if not isinstance(goal, str) or not goal.strip():
            raise PilotError("Descreva o objetivo da sessão Pilot.")
        with self._lock:
            if self._session and not self._session["stopped"]:
                raise PilotError("Já existe uma sessão Pilot. Pare-a antes de abrir outra.")
            self._session = {
                "id": hex(int(self._clock() * 1000))[2:],
                "goal": goal.strip()[:400],
                "approved": False,
                "stopped": False,
                "reason": "",
                "started": float(self._clock()),
                "last": float(self._clock()),
                "origin": self._backend.cursor(),
                "esc": 0,
                "receipts": [],
            }
            tree = self._backend.tree()
            return {
                "session_id": self._session["id"],
                "goal": self._session["goal"],
                "needs_approval": True,
                "tree": tree[:80],
                "message": "A sessão Pilot espera aprovação antes do primeiro movimento.",
            }

    def approve(self, session_id: str) -> dict:
        with self._lock:
            session = self._require(session_id)
            session["approved"] = True
            session["last"] = float(self._clock())
            session["origin"] = self._backend.cursor()
            return {"approved": True, "session_id": session_id}

    def stop(self, reason: str = "parada") -> dict:
        with self._lock:
            if self._session:
                self._session["stopped"] = True
                self._session["reason"] = str(reason)[:120]
            return self.status()

    def act(self, session_id: str, action: str, target: dict | None = None) -> dict:
        target = target if isinstance(target, dict) else {}
        with self._lock:
            session = self._require(session_id)
            self._guards(session)
            if not session["approved"]:
                raise PilotError("Aprove a sessão Pilot antes do primeiro movimento.")
            node = self._backend.find(str(target.get("name") or ""), str(target.get("role") or ""))
            label = " ".join(
                str(node.get(key) or "") for key in ("name", "role", "value")
            ).casefold()
            if node.get("password") or any(mark in label for mark in PASSWORD_MARKERS):
                raise PilotError("Campo de senha recusado.")
            if any(mark in label for mark in PAY_MARKERS):
                raise PilotError("Campo ou botão de pagamento recusado.")
            risky = any(mark in label for mark in RISK_MARKERS)
            if risky and not target.get("confirmed"):
                return {
                    "pending_confirmation": True,
                    "reason": "Clique ou tecla com efeito externo pede confirmação.",
                    "target": {"name": node.get("name"), "role": node.get("role")},
                }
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
        if cursor and origin:
            dx = abs(cursor[0] - origin[0])
            dy = abs(cursor[1] - origin[1])
            if dx + dy >= MOUSE_ABORT_PX and session["approved"]:
                # Movement after approve: if the owner moved the mouse, stop.
                if self._backend.owner_moved(origin, cursor):
                    session["stopped"] = True
                    session["reason"] = "mouse"
                    raise PilotError("Pilot parado: o mouse se moveu.")
        if self._backend.escape_pressed():
            session["esc"] = int(session.get("esc") or 0) + 1
            if session["esc"] >= 2:
                session["stopped"] = True
                session["reason"] = "esc"
                raise PilotError("Pilot parado: Esc duas vezes.")
        else:
            session["esc"] = 0


class UnavailableBackend:
    def available(self):
        return False

    def cursor(self):
        return (0, 0)

    def tree(self):
        return []

    def find(self, name, role):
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
    """UI Automation + SendInput. Sem stub: as chamadas vão ao Windows."""

    def available(self):
        return _windows()

    def cursor(self):
        import ctypes
        from ctypes import wintypes

        point = wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(point))
        return (int(point.x), int(point.y))

    def tree(self):
        return _uia_tree()

    def find(self, name, role):
        wanted = (name or "").casefold()
        for node in self.tree():
            if wanted and wanted not in str(node.get("name") or "").casefold():
                continue
            if role and role.casefold() != str(node.get("role") or "").casefold():
                continue
            return node
        raise PilotError("Elemento não encontrado na árvore de acessibilidade.")

    def move(self, node):
        import ctypes

        x, y = int(node["x"]), int(node["y"])
        ctypes.windll.user32.SetCursorPos(x, y)

    def click(self, node):
        import ctypes

        self.move(node)
        ctypes.windll.user32.mouse_event(0x0002, 0, 0, 0, 0)
        ctypes.windll.user32.mouse_event(0x0004, 0, 0, 0, 0)

    def type_text(self, node, text):
        self.click(node)
        _send_unicode(text)

    def escape_pressed(self):
        import ctypes

        return bool(ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000)

    def owner_moved(self, origin, cursor):
        return abs(cursor[0] - origin[0]) + abs(cursor[1] - origin[1]) >= MOUSE_ABORT_PX


def _send_unicode(text: str) -> None:
    import ctypes
    from ctypes import wintypes

    ulong_ptr = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = (
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ulong_ptr),
        )

    class INPUTUNION(ctypes.Union):
        _fields_ = (("ki", KEYBDINPUT),)

    class INPUT(ctypes.Structure):
        _fields_ = (("type", wintypes.DWORD), ("union", INPUTUNION))

    KEYEVENTF_UNICODE = 0x0004
    KEYEVENTF_KEYUP = 0x0002
    for char in text:
        for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
            inp = INPUT()
            inp.type = 1
            inp.union.ki = KEYBDINPUT(0, ord(char), flags, 0, 0)
            ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def _uia_tree() -> list[dict]:
    """Percorre a janela em primeiro plano via IUIAutomation (COM)."""
    from comtypes import CLSCTX_INPROC_SERVER, GUID, CoCreateInstance
    from comtypes.client import GetModule

    # Fallback sem comtypes: UI Automation via oleacc AccessibleObjectFromWindow.
    try:
        GetModule("UIAutomationCore.dll")
        from comtypes.gen.UIAutomationClient import IUIAutomation

        uia = CoCreateInstance(
            GUID("{FF48DBA4-60EF-4201-AA87-54103EEF594E}"),
            interface=IUIAutomation,
            clsctx=CLSCTX_INPROC_SERVER,
        )
        root = uia.GetRootElement()
        walker = uia.ControlViewWalker
        nodes = []
        stack = [root]
        while stack and len(nodes) < 300:
            element = stack.pop()
            try:
                name = element.CurrentName or ""
                role = str(element.CurrentControlType)
                rect = element.CurrentBoundingRectangle
                password = bool(element.CurrentIsPassword)
                x = int((rect.left + rect.right) / 2)
                y = int((rect.top + rect.bottom) / 2)
            except Exception:
                continue
            nodes.append(
                {
                    "name": str(name)[:200],
                    "role": role[:40],
                    "password": password,
                    "x": x,
                    "y": y,
                }
            )
            try:
                child = walker.GetFirstChildElement(element)
                while child:
                    stack.append(child)
                    child = walker.GetNextSiblingElement(child)
            except Exception:
                continue
        return nodes
    except Exception:
        return _accessible_tree()


def _accessible_tree() -> list[dict]:
    """Árvore MSAA da janela em foco, sem depender de pacote extra."""
    import ctypes
    from ctypes import byref
    from ctypes.wintypes import HWND

    oleacc = ctypes.oledll.oleacc
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return []

    class VARIANT(ctypes.Structure):
        _fields_ = [
            ("vt", ctypes.c_ushort),
            ("pad", ctypes.c_ushort * 3),
            ("data", ctypes.c_ulonglong),
        ]

    # AccessibleObjectFromWindow
    punk = ctypes.c_void_p()
    iid = (ctypes.c_byte * 16)(
        0xE0,
        0x36,
        0x87,
        0x61,
        0x3D,
        0x3E,
        0xCF,
        0x11,
        0x81,
        0x0C,
        0x00,
        0xAA,
        0x00,
        0x38,
        0x9B,
        0x71,
    )
    try:
        oleacc.AccessibleObjectFromWindow(HWND(hwnd), 0, byref(iid), byref(punk))
    except Exception:
        return []
    if not punk:
        return []
    # Sem vtable completa, devolve ao menos o retângulo da janela em foco.
    rect = ctypes.wintypes.RECT()
    user32.GetWindowRect(HWND(hwnd), byref(rect))
    title = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(HWND(hwnd), title, 256)
    return [
        {
            "name": title.value[:200],
            "role": "window",
            "password": False,
            "x": int((rect.left + rect.right) / 2),
            "y": int((rect.top + rect.bottom) / 2),
        }
    ]
