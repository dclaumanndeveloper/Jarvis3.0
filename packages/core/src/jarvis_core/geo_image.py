"""Header-only checks for a still camera image. The bytes are never decoded or rendered here."""

from __future__ import annotations

import re
import struct

MAX_IMAGE_BYTES = 2 * 1024 * 1024
MAX_SIDE = 4096
MAX_PIXELS = 12_000_000
IMAGE_HOST = "weathercam.digitraffic.fi"
CAMERA_ID = re.compile(r"C\d{7}")
_SOF = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}


def image_path(camera_id):
    """The only image address ever fetched: derived from a validated camera id, never given by a caller."""
    if not isinstance(camera_id, str) or not CAMERA_ID.fullmatch(camera_id):
        raise ValueError("Câmera inválida.")
    return f"/{camera_id}.jpg"


def _jpeg_size(data):
    position, length = 2, len(data)
    while position + 4 <= length:
        if data[position] != 0xFF:
            raise ValueError("JPEG inválido.")
        marker = data[position + 1]
        if marker == 0xFF:
            position += 1
            continue
        if marker in (0x01, 0xD8) or 0xD0 <= marker <= 0xD7:
            position += 2
            continue
        size = struct.unpack(">H", data[position + 2 : position + 4])[0]
        if size < 2:
            raise ValueError("JPEG inválido.")
        if marker in _SOF:
            if position + 9 > length:
                raise ValueError("JPEG inválido.")
            height, width = struct.unpack(">HH", data[position + 5 : position + 9])
            return width, height
        if marker == 0xDA:
            break
        position += 2 + size
    raise ValueError("JPEG sem dimensões.")


def image_info(data):
    """Return (mime, width, height) for a JPEG or PNG within the size limits, or raise ValueError."""
    if not isinstance(data, (bytes, bytearray)) or not 16 <= len(data) <= MAX_IMAGE_BYTES:
        raise ValueError("Imagem fora do limite de tamanho.")
    data = bytes(data)
    if data.startswith(b"\xff\xd8\xff"):
        mime, (width, height) = "image/jpeg", _jpeg_size(data)
    elif data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR" and len(data) >= 24:
        mime, (width, height) = "image/png", struct.unpack(">II", data[16:24])
    else:
        raise ValueError("O arquivo não é JPEG nem PNG.")
    if not (1 <= width <= MAX_SIDE and 1 <= height <= MAX_SIDE and width * height <= MAX_PIXELS):
        raise ValueError("Dimensões da imagem fora do limite.")
    return mime, width, height
