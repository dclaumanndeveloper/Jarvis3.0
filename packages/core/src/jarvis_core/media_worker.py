"""One bounded Windows volume/media-key operation per subprocess; no shell.

The parent kills this process on deadline. COM and SendInput stay out of the
core so a native fault cannot take notes, tasks or the conversation down.
"""

import json
import sys

KEYS = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1}
_STATE = {"applied": False}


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
    raise ValueError("Pedido inválido.")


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
    read, set_volume, set_mute = _endpoint()
    if value["action"] == "set_volume":
        set_volume(value["level"])
    elif value["action"] == "set_mute":
        set_mute(value["muted"])
    return {"ok": True, **read()}


def main():
    try:
        print(json.dumps(operate(json.loads(sys.stdin.buffer.read(1025)))))
    except Exception:
        # No native diagnostics, device names or environment in the output.
        print(json.dumps({"ok": False, "applied": _STATE["applied"]}))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
