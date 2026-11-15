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
import sys
import time
import zlib
from pathlib import Path

from .desktop import APPS, FOLDERS, safe_download, site_url, user_folder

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


def operate(value):
    if sys.platform != "win32":
        raise OSError("Windows")
    if value == {"action": "screenshot"}:
        return capture(user_folder("imagens"))
    if value == {"action": "lock_screen"}:
        return _lock()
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
