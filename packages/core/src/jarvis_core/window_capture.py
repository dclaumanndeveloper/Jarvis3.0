"""One frame of the window in front, chosen automatically on Windows (Phase 10).

The panel asks for it with an explicit click and a three-second countdown, so the person can bring
the window they want to the front. Only that window's pixels are read, once, through the Windows
GDI (``PrintWindow``); the window title is never read, only the application name is returned to be
shown. The frame is reduced to the same canonical PNG the vision panel produces (at most 768 pixels
per side and 512 KiB), returned to the panel for review and never kept: analysing it still goes
through the reviewed, single-use local vision flow. The Jarvis window itself is refused.
"""

from __future__ import annotations

import base64
import os
import struct
import sys
import zlib

from .vision_png import MAX_BYTES, MAX_SIDE, validate_png

MAX_SOURCE_SIDE = 8192
MAX_SOURCE_PIXELS = 20_000_000


class WindowCaptureError(ValueError):
    pass


def _png(width, height, rgb):
    rows = b"".join(b"\x00" + rgb[y * width * 3 : (y + 1) * width * 3] for y in range(height))

    def chunk(kind, data):
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows, 9))
        + chunk(b"IEND", b"")
    )


def _reduce(width, height, bgra, side):
    """Nearest-centre sampling of a top-down BGRA buffer so the longer side is at most ``side``."""
    ratio = min(1.0, side / max(width, height))
    out_w, out_h = max(1, round(width * ratio)), max(1, round(height * ratio))
    columns = [min(width - 1, int((ox + 0.5) * width / out_w)) * 4 for ox in range(out_w)]
    rgb = bytearray(out_w * out_h * 3)
    view = memoryview(bgra)
    o = 0
    for oy in range(out_h):
        base = min(height - 1, int((oy + 0.5) * height / out_h)) * width * 4
        for column in columns:
            i = base + column
            rgb[o], rgb[o + 1], rgb[o + 2] = view[i + 2], view[i + 1], view[i]
            o += 3
    return out_w, out_h, bytes(rgb)


def canonical_png(width, height, bgra):
    """The panel's canonical frame: RGB PNG, at most 768 px per side and 512 KiB, base64."""
    if (
        not isinstance(width, int)
        or not isinstance(height, int)
        or width < 1
        or height < 1
        or width > MAX_SOURCE_SIDE
        or height > MAX_SOURCE_SIDE
        or width * height > MAX_SOURCE_PIXELS
    ):
        raise WindowCaptureError("Janela de até 20 megapixels e 8.192 pixels por lado.")
    if not isinstance(bgra, (bytes, bytearray)) or len(bgra) != width * height * 4:
        raise WindowCaptureError("Leitura da janela incompleta.")
    side = MAX_SIDE
    for _ in range(6):
        out_w, out_h, rgb = _reduce(width, height, bgra, side)
        data = _png(out_w, out_h, rgb)
        if len(data) <= MAX_BYTES:
            encoded = base64.b64encode(data).decode("ascii")
            validate_png(encoded)  # the same validator the analysis uses
            return {"png": encoded, "width": out_w, "height": out_h}
        side = int(side / 1.5)
    raise WindowCaptureError("Não foi possível reduzir o quadro da janela até 512 KiB.")


def own_processes():
    return {os.getpid(), os.getppid()}


class WindowsScreen:
    """The real Windows adapter (ctypes, user32/gdi32); constructed only on Windows."""

    def __init__(self):
        if sys.platform != "win32":
            raise WindowCaptureError("A captura automática da janela ativa só existe no Windows.")
        import ctypes
        from ctypes import wintypes

        self._ctypes, self._wintypes = ctypes, wintypes
        self._user32, self._gdi32 = ctypes.windll.user32, ctypes.windll.gdi32

    def foreground(self):
        """(handle, pid, minimized) of the window in front."""
        window = self._user32.GetForegroundWindow()
        if not window:
            return None
        pid = self._wintypes.DWORD()
        self._user32.GetWindowThreadProcessId(window, self._ctypes.byref(pid))
        return window, int(pid.value), bool(self._user32.IsIconic(window))

    def app_name(self):
        from .screen_time import windows_foreground

        try:
            return windows_foreground()
        except (OSError, ValueError):
            return None

    def pixels(self, window):
        """(width, height, top-down BGRA) of one window, read once."""
        ctypes, wintypes, user32, gdi32 = self._ctypes, self._wintypes, self._user32, self._gdi32
        rect = wintypes.RECT()
        if not user32.GetWindowRect(window, ctypes.byref(rect)):
            raise WindowCaptureError("Não foi possível medir a janela ativa.")
        width, height = rect.right - rect.left, rect.bottom - rect.top
        if (
            width < 1
            or height < 1
            or width > MAX_SOURCE_SIDE
            or height > MAX_SOURCE_SIDE
            or width * height > MAX_SOURCE_PIXELS
        ):
            raise WindowCaptureError("Janela de até 20 megapixels e 8.192 pixels por lado.")

        class Header(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD),
                ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD),
            ]

        source = user32.GetWindowDC(window)
        memory = gdi32.CreateCompatibleDC(source)
        bitmap = gdi32.CreateCompatibleBitmap(source, width, height)
        previous = gdi32.SelectObject(memory, bitmap)
        try:
            if not user32.PrintWindow(window, memory, 2):  # PW_RENDERFULLCONTENT
                raise WindowCaptureError("O Windows não entregou o conteúdo da janela ativa.")
            header = Header(ctypes.sizeof(Header), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
            buffer = ctypes.create_string_buffer(width * height * 4)
            if (
                gdi32.GetDIBits(memory, bitmap, 0, height, buffer, ctypes.byref(header), 0)
                != height
            ):
                raise WindowCaptureError("Leitura da janela incompleta.")
            return width, height, buffer.raw
        finally:
            gdi32.SelectObject(memory, previous)
            gdi32.DeleteObject(bitmap)
            gdi32.DeleteDC(memory)
            user32.ReleaseDC(window, source)


class WindowCapture:
    def __init__(self, screen_factory=WindowsScreen, *, own=own_processes):
        self._factory, self._own = screen_factory, own

    def available(self):
        return sys.platform == "win32"

    def capture(self):
        screen = self._factory()
        front = screen.foreground()
        if front is None:
            raise WindowCaptureError("Nenhuma janela está na frente agora.")
        window, pid, minimized = front
        if pid in self._own():
            raise WindowCaptureError(
                "A janela do Jarvis estava na frente. Clique na janela que você quer durante a "
                "contagem."
            )
        if minimized:
            raise WindowCaptureError("A janela da frente está minimizada.")
        width, height, bgra = screen.pixels(window)
        frame = canonical_png(width, height, bgra)
        app = screen.app_name()
        return {
            **frame,
            "app": app if isinstance(app, str) and 0 < len(app) <= 80 else None,
            "note": (
                "Quadro único da janela que estava na frente, só para você revisar. Nada foi "
                "guardado nem "
                "enviado; o título da janela não foi lido. Para analisar, siga a revisão da "
                "Visão local."
            ),
        }
