"""One bounded Windows volume/media operation per subprocess; no free shell.

The parent kills this process on deadline. COM, SendInput and the fixed
PowerShell media-session script stay out of the core so a native fault cannot
take notes, tasks or the conversation down.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote_plus

KEYS = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1}
COMMANDS = ("play", "pause", "next", "previous")
STATES = {"Playing", "Paused", "Stopped", "Closed", "Opened", "Changing"}
REASONS = {"ambiguous", "missing", "unsupported", "unavailable", "context_changed"}
SEARCH_URL = "https://www.youtube.com/results?search_query="
WATCH_URL = "https://www.youtube.com/watch?v="  # phase 16.5: one exact video, fixed host
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_STATE = {"applied": False}


def _line(value, limit):
    return (
        isinstance(value, str)
        and 1 <= len(value) <= limit
        and value == value.strip()
        and not any(ord(character) < 32 or ord(character) == 127 for character in value)
    )


def validate(value):
    """Revalidate the parent's request; the worker never trusts its input."""
    if not isinstance(value, dict):
        raise ValueError("Pedido inválido.")
    action = value.get("action")
    if action == "status" and set(value) == {"action"}:
        return value
    level = value.get("level")
    if (
        action == "set_volume"
        and set(value) == {"action", "level"}
        and isinstance(level, int)
        and not isinstance(level, bool)
        and 0 <= level <= 100
    ):
        return value
    if (
        action == "set_mute"
        and set(value) == {"action", "muted"}
        and isinstance(value["muted"], bool)
    ):
        return value
    if action == "key" and set(value) == {"action", "key"} and value["key"] in KEYS:
        return value
    if action == "sessions" and set(value) == {"action"}:
        return value
    if (
        action == "session"
        and set(value) == {"action", "command", "app_id"}
        and value["command"] in COMMANDS
        and _line(value["app_id"], 512)
    ):
        return value
    if action == "open_search" and set(value) == {"action", "query"} and _line(value["query"], 200):
        return value
    if (
        action == "open_video"
        and set(value) == {"action", "video_id"}
        and isinstance(value["video_id"], str)
        and VIDEO_ID.fullmatch(value["video_id"])
    ):
        return value
    raise ValueError("Pedido inválido.")


class Refused(Exception):
    """The session bridge answered without attempting the command."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason if reason in REASONS else "unavailable"


def effect_observed(command, before, after):
    """Ported from Jarvis 2.0: a state or track change seen in the same session."""
    if not before.get("app_id") or before.get("app_id") != after.get("app_id"):
        return False
    if command in {"play", "pause"}:
        return after.get("state") == {"play": "Playing", "pause": "Paused"}[command]
    # Metadata alone can change within the same item. Require timeline evidence too.
    titles = (before.get("title"), after.get("title"))
    if not all(isinstance(value, str) and 0 < len(value) <= 160 for value in titles):
        return False
    numbers = [
        before.get("position"),
        after.get("position"),
        before.get("duration"),
        after.get("duration"),
    ]
    if not all(type(value) in (int, float) and 0 <= value < 1e9 for value in numbers):
        return False
    old_position, new_position, old_length, new_length = numbers
    return bool(
        titles[0] != titles[1]
        and new_position <= 2
        and (old_position >= 3 or abs(new_length - old_length) >= 1)
    )


def decode_sessions(value):
    """Bound and clean the bridge listing; titles are data, never commands."""
    if not isinstance(value, dict) or value.get("ok") is not True:
        raise Refused("unavailable")
    items, current = value.get("sessions"), value.get("current_app_id", "")
    if (
        not isinstance(current, str)
        or len(current) > 512
        or not isinstance(items, list)
        or len(items) > 32
    ):
        raise ValueError("Listagem inválida.")
    cleaned = []
    for item in items:
        if not isinstance(item, dict) or not _line(item.get("app_id"), 512):
            raise ValueError("Sessão inválida.")
        title = "".join(
            character if ord(character) >= 32 and ord(character) != 127 else " "
            for character in str(item.get("title", ""))
        )
        cleaned.append(
            {
                "app_id": item["app_id"],
                "title": title[:160].strip(),
                "state": item.get("state") if item.get("state") in STATES else None,
            }
        )
    return {"ok": True, "sessions": cleaned, "current_app_id": current}


def decode_control(command, app_id, value):
    """Turn the bridge observation into accepted/observed for one exact session."""
    if not isinstance(value, dict) or type(value.get("ok")) is not bool:
        raise ValueError("Recibo inválido.")
    if not value["ok"]:
        if value.get("attempted") is False:
            raise Refused(value.get("reason"))
        raise ValueError("Resultado incerto.")
    before, after = value.get("before"), value.get("after")
    if (
        not isinstance(before, dict)
        or not isinstance(after, dict)
        or type(value.get("accepted")) is not bool
    ):
        raise ValueError("Observação inválida.")
    identity = before.get("app_id")
    if (
        not isinstance(identity, str)
        or identity.casefold() != app_id.casefold()
        or after.get("app_id") != identity
    ):
        raise ValueError("Destino de mídia divergente.")
    state = after.get("state")
    return {
        "ok": True,
        "accepted": value["accepted"],
        "observed": value["accepted"] and effect_observed(command, before, after),
        "state": state if state in STATES else None,
    }


def _session_bridge(action, app_id):
    """Run the fixed script with a validated action; JSON goes through stdin."""
    executable = (
        Path(os.environ.get("SystemRoot", r"C:\Windows"))
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    if not executable.is_file():
        raise Refused("unavailable")
    if action != "list":
        _STATE["applied"] = True
    completed = subprocess.run(
        [
            str(executable),
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-Mta",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(Path(__file__).with_name("media_session.ps1")),
            "-Action",
            action,
        ],
        input=json.dumps({"app_id": app_id}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if completed.returncode or len(completed.stdout) > 65536:
        raise ValueError("Ponte de mídia falhou.")
    return json.loads(completed.stdout)


def _endpoint():
    """Default render endpoint volume (IAudioEndpointVolume) via raw vtables."""
    import ctypes

    class GUID(ctypes.Structure):
        _fields_ = [
            ("a", ctypes.c_ulong),
            ("b", ctypes.c_ushort),
            ("c", ctypes.c_ushort),
            ("d", ctypes.c_ubyte * 8),
        ]

    ole32 = ctypes.WinDLL("ole32")
    ole32.CLSIDFromString.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(GUID)]
    ole32.CLSIDFromString.restype = ctypes.c_long
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(GUID),
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.c_long

    def guid(text):
        value = GUID()
        if ole32.CLSIDFromString(text, ctypes.byref(value)) < 0:
            raise OSError("GUID")
        return value

    def call(pointer, index, *arguments, argtypes):
        if not pointer.value:
            raise OSError("COM")
        vtable = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        function = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtable[index])
        if function(pointer, *arguments) < 0:
            raise OSError("COM")

    # The process exits after one operation, which releases COM and interfaces.
    if ole32.CoInitializeEx(None, 0x2) < 0:
        raise OSError("COM")
    enumerator, device, endpoint = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    if (
        ole32.CoCreateInstance(
            ctypes.byref(guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}")),
            None,
            23,
            ctypes.byref(guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}")),
            ctypes.byref(enumerator),
        )
        < 0
    ):
        raise OSError("COM")
    # IMMDeviceEnumerator::GetDefaultAudioEndpoint(eRender, eMultimedia).
    call(
        enumerator,
        4,
        0,
        1,
        ctypes.byref(device),
        argtypes=(ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)),
    )
    # IMMDevice::Activate(IID_IAudioEndpointVolume, CLSCTX_ALL).
    call(
        device,
        3,
        ctypes.byref(guid("{5CDF2C82-841E-4546-9722-0CF74078229A}")),
        23,
        None,
        ctypes.byref(endpoint),
        argtypes=(
            ctypes.POINTER(GUID),
            ctypes.c_ulong,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ),
    )

    def read():
        level, muted = ctypes.c_float(), ctypes.c_int()
        call(endpoint, 9, ctypes.byref(level), argtypes=(ctypes.POINTER(ctypes.c_float),))
        call(endpoint, 15, ctypes.byref(muted), argtypes=(ctypes.POINTER(ctypes.c_int),))
        if not 0 <= level.value <= 1:
            raise OSError("COM")
        return {"volume": round(level.value * 100), "muted": bool(muted.value)}

    def set_volume(level):
        _STATE["applied"] = True
        call(
            endpoint,
            7,
            ctypes.c_float(level / 100),
            None,
            argtypes=(ctypes.c_float, ctypes.c_void_p),
        )

    def set_mute(muted):
        _STATE["applied"] = True
        call(endpoint, 14, int(muted), None, argtypes=(ctypes.c_int, ctypes.c_void_p))

    return read, set_volume, set_mute


def _send_key(code):
    import ctypes

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", ctypes.c_ushort),
            ("wScan", ctypes.c_ushort),
            ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", ctypes.c_long),
            ("dy", ctypes.c_long),
            ("mouseData", ctypes.c_ulong),
            ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class INPUTUNION(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", ctypes.c_ulong), ("u", INPUTUNION)]

    user32 = ctypes.WinDLL("user32")
    user32.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = ctypes.c_uint
    events = (INPUT * 2)()
    for index, flags in enumerate((0, 0x2)):  # key down, KEYEVENTF_KEYUP
        events[index].type = 1  # INPUT_KEYBOARD
        events[index].u.ki.wVk = code
        events[index].u.ki.dwFlags = flags
    _STATE["applied"] = True
    return int(user32.SendInput(2, events, ctypes.sizeof(INPUT)))


def operate(value):
    value = validate(value)
    if sys.platform != "win32":
        raise OSError("Windows")
    if value["action"] == "key":
        sent = _send_key(KEYS[value["key"]])
        if sent != 2:
            raise OSError("SendInput")
        return {"ok": True, "events": sent}
    if value["action"] == "sessions":
        return decode_sessions(_session_bridge("list", ""))
    if value["action"] == "session":
        result = _session_bridge(value["command"], value["app_id"])
        return decode_control(value["command"], value["app_id"], result)
    if value["action"] == "open_search":
        # Default browser only; the fixed host and the encoded query are the whole URL.
        _STATE["applied"] = True
        os.startfile(SEARCH_URL + quote_plus(value["query"]))
        return {"ok": True}
    if value["action"] == "open_video":
        _STATE["applied"] = True
        os.startfile(WATCH_URL + value["video_id"])
        return {"ok": True}
    read, set_volume, set_mute = _endpoint()
    if value["action"] == "set_volume":
        set_volume(value["level"])
    elif value["action"] == "set_mute":
        set_mute(value["muted"])
    return {"ok": True, **read()}


def main():
    try:
        print(json.dumps(operate(json.loads(sys.stdin.buffer.read(4097)))))
    except Refused as refused:
        print(json.dumps({"ok": False, "applied": False, "reason": refused.reason}))
        raise SystemExit(1) from None
    except Exception:
        # No native diagnostics, device names or environment in the output.
        print(json.dumps({"ok": False, "applied": _STATE["applied"]}))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
