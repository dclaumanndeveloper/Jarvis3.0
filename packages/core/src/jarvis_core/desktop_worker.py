"""One bounded Windows desktop operation per subprocess; fixed targets, no shell.

The parent kills this process on deadline. Openings use only ``os.startfile``:
a folder, a document, an HTTPS address or one listed application, with no
command line, arguments or verb from the request. A capture copies the screen
through GDI into a new PNG in the user's Pictures folder; a lock asks Windows
to lock the workstation.
"""

import json
import os
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

from .desktop import (
    APPS,
    CLOSABLE,
    FOLDERS,
    POWER_DELAYS,
    SLEEP_ACTIONS,
    SLEEP_DELAY,
    safe_download,
    site_url,
    user_folder,
)
from .desktop_more import (
    BROWSERS,
    CLOSABLE_PACKAGED,
    close_packaged,
    start_apps,
    start_matches,
    url_argument,
)

_STATE = {"applied": False}


def target(value):
    """Revalidate the parent's request and resolve the one thing to open."""
    if not isinstance(value, dict):
        raise ValueError("Pedido inválido.")
    action = value.get("action")
    if action == "open_folder" and set(value) == {"action", "folder"}:
        if isinstance(value["folder"], str) and value["folder"] in FOLDERS:
            return str(user_folder(value["folder"]))
    if action == "open_download" and set(value) == {"action", "name"}:
        return str(safe_download(user_folder("downloads"), value["name"]))
    if action == "open_site" and set(value) == {"action", "url"}:
        url = value["url"]
        if isinstance(url, str) and "://" in url and site_url(url) == url:
            return url
    if action == "open_app" and set(value) == {"action", "app"}:
        if isinstance(value["app"], str) and value["app"] in APPS:
            kind, name = APPS[value["app"]]
            if kind != "system":
                return name
            path = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / name
            if path.is_file():
                return str(path)
    raise ValueError("Pedido inválido.")


def encode_png(width, height, bgra):
    """8-bit RGB PNG from top-down BGRA rows; alpha from GDI is meaningless."""
    if (
        not 0 < width <= 32767
        or not 0 < height <= 32767
        or width * height > 64_000_000
        or len(bgra) != width * height * 4
    ):
        raise ValueError("Imagem inválida.")
    rgb = bytearray(width * height * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = bgra[2::4], bgra[1::4], bgra[0::4]
    stride, rows = width * 3, bytearray()
    for start in range(0, len(rgb), stride):
        rows += b"\0"
        rows += rgb[start : start + stride]

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes(rows), 6))
        + chunk(b"IEND", b"")
    )


def _screen_pixels():
    """Copy the whole virtual screen (all monitors) as top-down BGRA."""
    import ctypes

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", ctypes.c_ulong),
            ("biWidth", ctypes.c_long),
            ("biHeight", ctypes.c_long),
            ("biPlanes", ctypes.c_ushort),
            ("biBitCount", ctypes.c_ushort),
            ("biCompression", ctypes.c_ulong),
            ("biSizeImage", ctypes.c_ulong),
            ("biXPelsPerMeter", ctypes.c_long),
            ("biYPelsPerMeter", ctypes.c_long),
            ("biClrUsed", ctypes.c_ulong),
            ("biClrImportant", ctypes.c_ulong),
        ]

    user32, gdi32 = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    pointer, integer = ctypes.c_void_p, ctypes.c_int
    user32.GetSystemMetrics.argtypes, user32.GetSystemMetrics.restype = [integer], integer
    user32.GetDC.argtypes, user32.GetDC.restype = [pointer], pointer
    user32.ReleaseDC.argtypes, user32.ReleaseDC.restype = [pointer, pointer], integer
    gdi32.CreateCompatibleDC.argtypes, gdi32.CreateCompatibleDC.restype = [pointer], pointer
    gdi32.CreateCompatibleBitmap.argtypes = [pointer, integer, integer]
    gdi32.CreateCompatibleBitmap.restype = pointer
    gdi32.SelectObject.argtypes, gdi32.SelectObject.restype = [pointer, pointer], pointer
    gdi32.BitBlt.argtypes = [
        pointer, integer, integer, integer, integer, pointer, integer, integer, ctypes.c_ulong,
    ]
    gdi32.BitBlt.restype = integer
    gdi32.GetDIBits.argtypes = [
        pointer, pointer, ctypes.c_uint, ctypes.c_uint, pointer, pointer, ctypes.c_uint,
    ]
    gdi32.GetDIBits.restype = integer
    gdi32.DeleteObject.argtypes, gdi32.DeleteObject.restype = [pointer], integer
    gdi32.DeleteDC.argtypes, gdi32.DeleteDC.restype = [pointer], integer
    user32.SetProcessDPIAware()  # real pixels instead of a scaled, cropped copy
    left, top, width, height = (user32.GetSystemMetrics(index) for index in (76, 77, 78, 79))
    if not 0 < width <= 32767 or not 0 < height <= 32767 or width * height > 64_000_000:
        raise OSError("screen")
    screen = user32.GetDC(None)
    memory = gdi32.CreateCompatibleDC(screen) if screen else None
    bitmap = gdi32.CreateCompatibleBitmap(screen, width, height) if memory else None
    try:
        if not bitmap:
            raise OSError("GDI")
        previous = gdi32.SelectObject(memory, bitmap)
        # SRCCOPY | CAPTUREBLT includes layered windows.
        copied = gdi32.BitBlt(memory, 0, 0, width, height, screen, left, top, 0x40CC0020)
        gdi32.SelectObject(memory, previous)
        if not copied:
            raise OSError("BitBlt")
        header = BITMAPINFOHEADER()
        header.biSize, header.biWidth, header.biHeight = ctypes.sizeof(header), width, -height
        header.biPlanes, header.biBitCount, header.biCompression = 1, 32, 0
        buffer = ctypes.create_string_buffer(width * height * 4)
        if gdi32.GetDIBits(memory, bitmap, 0, height, buffer, ctypes.byref(header), 0) != height:
            raise OSError("GetDIBits")
        return width, height, buffer.raw
    finally:
        if bitmap:
            gdi32.DeleteObject(bitmap)
        if memory:
            gdi32.DeleteDC(memory)
        if screen:
            user32.ReleaseDC(None, screen)


def capture(directory, *, pixels=_screen_pixels, clock=time.localtime):
    """Write one new ``captura_<date>_<time>.png``; an existing file is never replaced."""
    directory = Path(directory)
    if not directory.is_absolute() or not directory.is_dir():
        raise ValueError("Pasta de destino inválida.")
    data = encode_png(*pixels())
    stamp = time.strftime("captura_%Y-%m-%d_%H-%M-%S", clock())
    for name in [f"{stamp}.png"] + [f"{stamp}_{index}.png" for index in range(2, 10)]:
        path = directory / name
        try:
            stream = path.open("xb")
        except FileExistsError:
            continue
        _STATE["applied"] = True
        try:
            with stream:
                stream.write(data)
        except OSError:
            path.unlink(missing_ok=True)
            _STATE["applied"] = False
            raise
        return {"ok": True, "file": name, "bytes": len(data)}
    raise OSError("name")


def _lock():
    import ctypes

    _STATE["applied"] = True
    if not ctypes.WinDLL("user32").LockWorkStation():
        _STATE["applied"] = False
        raise OSError("LockWorkStation")
    return {"ok": True}


_BRIGHTNESS_SCRIPT = (
    "$m = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop; "
    "if (-not $m) { exit 3 }; "
    "$m | Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{Timeout=[uint32]1; Brightness=[byte]%d} "
    "-ErrorAction Stop | Out-Null"
)
_CLIPBOARD_SET_SCRIPT = (
    "[Console]::InputEncoding = [Text.Encoding]::UTF8; "
    "$t = [Console]::In.ReadToEnd(); Set-Clipboard -Value $t"
)
_CLIPBOARD_CLEAR_SCRIPT = "Set-Clipboard -Value $null"


def _run_powershell(script, *, run, system_root, stdin=None):
    from .desktop_more import _powershell

    tool = _powershell(system_root)
    _STATE["applied"] = True
    result = run(
        [str(tool), "-NoProfile", "-NonInteractive", "-Command", script],
        shell=False,
        input=stdin,
        capture_output=True,
        timeout=10,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        _STATE["applied"] = False
        raise OSError("powershell")
    return {"ok": True}


def set_brightness(level, *, run=subprocess.run, system_root=None):
    """Set the built-in panel brightness through WMI. Only an integer 0-100 reaches the script."""
    if type(level) is not int or not 0 <= level <= 100:
        raise ValueError("Pedido inválido.")
    return _run_powershell(_BRIGHTNESS_SCRIPT % level, run=run, system_root=system_root)


def clipboard_set(text, *, run=subprocess.run, system_root=None):
    """Replace the clipboard text. The text travels on stdin, never inside the command line."""
    if not isinstance(text, str) or not 1 <= len(text) <= 500 or "\x00" in text:
        raise ValueError("Pedido inválido.")
    return _run_powershell(_CLIPBOARD_SET_SCRIPT, run=run, system_root=system_root, stdin=text.encode("utf-8"))


def clipboard_clear(*, run=subprocess.run, system_root=None):
    return _run_powershell(_CLIPBOARD_CLEAR_SCRIPT, run=run, system_root=system_root)


def _windows(image):
    """Visible, unowned top-level windows whose process image is exactly ``image``."""
    import ctypes
    from ctypes import wintypes

    user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    found, wanted = [], image.casefold()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):  # GW_OWNER
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        handle = kernel32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return True
        try:
            size = wintypes.DWORD(1024)
            buffer = ctypes.create_unicode_buffer(1024)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                if os.path.basename(buffer.value).casefold() == wanted:
                    found.append(hwnd)
        finally:
            kernel32.CloseHandle(handle)
        return True

    user32.EnumWindows(visit, 0)
    return found


def _post_close(hwnd):
    import ctypes

    return bool(ctypes.WinDLL("user32").PostMessageW(hwnd, 0x0010, 0, 0))  # WM_CLOSE


def power(action, *, run=subprocess.run, system_root=None):
    """Schedule or abort a Windows shutdown/restart with the fixed System32 tool.

    No shell and no text from the request: the delay and the flags are constants. A
    non-zero exit means Windows refused (for example one is already scheduled, or none
    is pending to abort), so nothing changed; a timeout may have scheduled it.
    """
    if action not in POWER_DELAYS:
        raise ValueError("Pedido inválido.")
    root = Path(system_root or os.environ.get("SystemRoot", r"C:\Windows"))
    tool = root / "System32" / "shutdown.exe"
    if not tool.is_file():
        raise OSError("shutdown.exe")
    flags = {"shutdown": ["/s"], "restart": ["/r"], "cancel_shutdown": ["/a"]}[action]
    command = [str(tool), *flags]
    if action != "cancel_shutdown":
        command += ["/t", str(POWER_DELAYS[action])]
    _STATE["applied"] = True
    result = run(command, shell=False, capture_output=True, timeout=10, check=False)
    if result.returncode != 0:
        _STATE["applied"] = False
        raise OSError("shutdown")
    return {"ok": True}


_HIBERNATE_CODE = (
    "import subprocess, sys, time\n"
    "time.sleep(float(sys.argv[2]))\n"
    "subprocess.run([sys.argv[1], '/h'], shell=False, check=False)\n"
)
_SUSPEND_CODE = (
    "import ctypes, sys, time\n"
    "time.sleep(float(sys.argv[1]))\n"
    "ctypes.WinDLL('powrprof').SetSuspendState(False, False, False)\n"
)


def sleep_system(action, *, popen=subprocess.Popen, system_root=None, python=None):
    """Hibernate or suspend a few seconds from now, from a detached helper.

    The helper is started with fixed code and fixed arguments (no shell, nothing from the request) so
    this worker can answer, and the core can record the receipt, before the computer goes down. A
    refusal to start the helper means nothing was scheduled. Whether Windows then hibernates or sleeps
    is not observable from here.
    """
    if action not in SLEEP_ACTIONS:
        raise ValueError("Pedido inválido.")
    if action == "hibernate":
        root = Path(system_root or os.environ.get("SystemRoot", r"C:\Windows"))
        tool = root / "System32" / "shutdown.exe"
        if not tool.is_file():
            raise OSError("shutdown.exe")
        arguments = ["-c", _HIBERNATE_CODE, str(tool), str(SLEEP_DELAY)]
    else:
        arguments = ["-c", _SUSPEND_CODE, str(SLEEP_DELAY)]
    command = [python or sys.executable, *arguments]
    detached = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    _STATE["applied"] = True
    try:
        try:
            popen(command, shell=False, close_fds=True, creationflags=detached | 0x01000000, stdin=subprocess.DEVNULL,
                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # CREATE_BREAKAWAY_FROM_JOB
        except OSError:
            # Some job objects forbid breakaway; the helper may then end with this worker.
            popen(command, shell=False, close_fds=True, creationflags=detached, stdin=subprocess.DEVNULL,
                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        _STATE["applied"] = False
        raise
    return {"ok": True}


def _query_trash():
    import ctypes
    from ctypes import wintypes

    class Info(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("i64Size", ctypes.c_longlong),
            ("i64NumItems", ctypes.c_longlong),
        ]

    info = Info(ctypes.sizeof(Info), 0, 0)
    if ctypes.WinDLL("shell32").SHQueryRecycleBinW(None, ctypes.byref(info)) != 0:
        raise OSError("SHQueryRecycleBin")
    return {"items": int(info.i64NumItems), "bytes": int(info.i64Size)}


def _empty_trash():
    import ctypes

    # NOCONFIRMATION | NOPROGRESSUI | NOSOUND: the review in Jarvis was the confirmation.
    if ctypes.WinDLL("shell32").SHEmptyRecycleBinW(None, None, 0x7) != 0:
        raise OSError("SHEmptyRecycleBin")


def empty_trash(expected, *, query=_query_trash, empty=_empty_trash):
    """Empty only if the bin still holds exactly what the review showed."""
    before = query()
    if before != expected:
        raise ValueError("A lixeira mudou desde a revisão.")
    _STATE["applied"] = True
    empty()
    return {"ok": True, "before": before, "after": query()}


def close_app(image, *, windows=_windows, post=_post_close, sleep=time.sleep, polls=6):
    """Ask each window to close (never terminate) and count what is left."""
    handles = windows(image)
    if not handles:
        return {"ok": True, "windows": 0, "remaining": 0}
    _STATE["applied"] = True
    for hwnd in handles:
        post(hwnd)
    remaining = len(windows(image))
    for _ in range(polls):
        if not remaining:
            break
        sleep(0.5)
        remaining = len(windows(image))
    return {"ok": True, "windows": len(handles), "remaining": min(remaining, len(handles))}


def operate(value):
    if sys.platform != "win32":
        raise OSError("Windows")
    if (
        isinstance(value, dict)
        and set(value) == {"action"}
        and value["action"] in POWER_DELAYS
    ):
        return power(value["action"])
    if isinstance(value, dict) and set(value) == {"action"} and value["action"] in SLEEP_ACTIONS:
        return sleep_system(value["action"])
    if value == {"action": "trash_status"}:
        return {"ok": True, **_query_trash()}
    if (
        isinstance(value, dict)
        and set(value) == {"action", "items", "bytes"}
        and value.get("action") == "empty_trash"
        and type(value["items"]) is int
        and type(value["bytes"]) is int
        and value["items"] > 0
    ):
        return empty_trash({"items": value["items"], "bytes": value["bytes"]})
    if (
        isinstance(value, dict)
        and set(value) == {"action", "app"}
        and value.get("action") == "close_app"
        and isinstance(value["app"], str)
        and value["app"] in CLOSABLE
    ):
        return close_app(CLOSABLE[value["app"]])
    if isinstance(value, dict) and set(value) == {"action", "name"} and value.get("action") == "find_start_app":
        matches, exact = start_matches(start_apps(), value["name"])
        return {"ok": True, "matches": matches, "exact": exact}
    if (
        isinstance(value, dict)
        and set(value) == {"action", "app"}
        and value.get("action") == "close_packaged"
        and value["app"] in CLOSABLE_PACKAGED
    ):
        return close_packaged(
            CLOSABLE_PACKAGED[value["app"]],
            windows=_windows,
            post=_post_close,
            sleep=time.sleep,
            mark=lambda: _STATE.update(applied=True),
        )
    if isinstance(value, dict) and set(value) == {"action", "app_id", "name"} and value.get("action") == "open_start_app":
        matches, exact = start_matches(start_apps(), value["name"])
        if not exact or not any(item["app_id"] == value["app_id"] for item in matches):
            raise ValueError("O aplicativo mudou no menu Iniciar.")
        _STATE["applied"] = True
        try:
            os.startfile("shell:AppsFolder\\" + value["app_id"])
        except OSError:
            _STATE["applied"] = False
            raise
        return {"ok": True}
    if isinstance(value, dict) and set(value) == {"action", "url", "browser"} and value.get("action") == "open_site_in":
        url = value["url"]
        if value["browser"] not in BROWSERS or site_url(url) != url or url_argument(url) != url:
            raise ValueError("Pedido inválido.")
        _STATE["applied"] = True
        try:
            # The browser executable comes from the fixed list; the checked URL is the only argument.
            os.startfile(BROWSERS[value["browser"]][1], "open", url)
        except OSError:
            _STATE["applied"] = False
            raise
        return {"ok": True}
    if value == {"action": "screenshot"}:
        return capture(user_folder("imagens"))
    if value == {"action": "lock_screen"}:
        return _lock()
    if isinstance(value, dict) and set(value) == {"action", "level"} and value.get("action") == "set_brightness":
        return set_brightness(value["level"])
    if isinstance(value, dict) and set(value) == {"action", "text"} and value.get("action") == "clipboard_set":
        return clipboard_set(value["text"])
    if value == {"action": "clipboard_clear"}:
        return clipboard_clear()
    resolved = target(value)
    _STATE["applied"] = True
    try:
        os.startfile(resolved)
    except OSError:
        # ShellExecute reports the failure before anything is shown.
        _STATE["applied"] = False
        raise
    return {"ok": True}


def main():
    try:
        print(json.dumps(operate(json.loads(sys.stdin.buffer.read(4097)))))
    except Exception:
        # No paths, file names or native diagnostics in the output.
        print(json.dumps({"ok": False, "applied": _STATE["applied"]}))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
