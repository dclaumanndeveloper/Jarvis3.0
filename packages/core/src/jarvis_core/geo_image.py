"""Header-only checks for a still camera image. The bytes are never decoded or rendered here."""

from __future__ import annotations

import re
import struct

MAX_IMAGE_BYTES = 2 * 1024 * 1024
MAX_SIDE = 4096
MAX_PIXELS = 12_000_000
IMAGE_HOST = "weathercam.digitraffic.fi"
CALTRANS_HOST = "cwwp2.dot.ca.gov"
IMAGE_HOSTS = frozenset({IMAGE_HOST, CALTRANS_HOST})
CAMERA_ID = re.compile(r"C\d{7}")
CALTRANS_ID = re.compile(r"[a-z0-9_-]{1,80}/[a-z0-9_-]{1,80}")
CALTRANS_PATH = re.compile(r"/data/d4/cctv/image/([a-z0-9_-]{1,80})/([a-z0-9_-]{1,80})\.jpg")
_SOF = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}


def image_path(camera_id):
    """The only image address ever fetched: derived from a validated camera id, never given by a caller."""
    if not isinstance(camera_id, str) or not CAMERA_ID.fullmatch(camera_id):
        raise ValueError("Câmera inválida.")
    return f"/{camera_id}.jpg"


def image_target(camera_id):
    """(host, path) of the only image a camera id can name; never taken from a caller or a provider."""
    if isinstance(camera_id, str) and CALTRANS_ID.fullmatch(camera_id):
        first, second = camera_id.split("/")
        return CALTRANS_HOST, f"/data/d4/cctv/image/{first}/{second}.jpg"
    return IMAGE_HOST, image_path(camera_id)


def caltrans_id(url):
    """The camera id for a Caltrans still-image URL, or ValueError if it is anything else."""
    from urllib.parse import urlsplit

    if not isinstance(url, str) or len(url) > 300:
        raise ValueError("Endereço de câmera inválido.")
    parts = urlsplit(url)
    if (
        parts.scheme != "https" or parts.netloc != CALTRANS_HOST or parts.query or parts.fragment
        or parts.username or parts.password or parts.port
    ):
        raise ValueError("Endereço de câmera inválido.")
    match = CALTRANS_PATH.fullmatch(parts.path)
    if not match:
        raise ValueError("Endereço de câmera inválido.")
    return f"{match.group(1)}/{match.group(2)}"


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
