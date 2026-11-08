"""Bounded canvas PNG input, without paths, animated images or metadata forwarding."""

import base64
import binascii
import hashlib
import struct
import zlib

MAX_BYTES = 512 * 1024
MAX_SIDE = 768
SIGNATURE = b"\x89PNG\r\n\x1a\n"


def validate_png(encoded):
    if not isinstance(encoded, str) or not 1 <= len(encoded) <= (MAX_BYTES + 2) // 3 * 4:
        raise ValueError("PNG deve ter no máximo 512 KiB.")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("Imagem base64 inválida.") from exc
    if len(data) > MAX_BYTES or not data.startswith(SIGNATURE):
        raise ValueError("Use PNG RGB/RGBA de 8 bits, convertido pelo painel.")
    offset, chunks, compressed, width, height, channels = 8, [], bytearray(), 0, 0, 0
    ended, seen_data, data_closed, count = False, False, False, 0
    while offset < len(data):
        count += 1
        if count > 1024 or offset + 12 > len(data):
            raise ValueError("Estrutura PNG inválida.")
        length = int.from_bytes(data[offset : offset + 4], "big")
        end = offset + length + 12
        if end > len(data):
            raise ValueError("PNG truncado.")
        kind, content = data[offset + 4 : offset + 8], data[offset + 8 : end - 4]
        if zlib.crc32(kind + content) != int.from_bytes(data[end - 4 : end], "big"):
            raise ValueError("CRC PNG inválido.")
        if count == 1:
            if kind != b"IHDR" or length != 13:
                raise ValueError("Cabeçalho PNG inválido.")
            width, height, depth, color, compression, filtering, interlace = struct.unpack(
                ">IIBBBBB", content
            )
            if (
                not 1 <= width <= MAX_SIDE
                or not 1 <= height <= MAX_SIDE
                or depth != 8
                or color not in (2, 6)
                or compression
                or filtering
                or interlace
            ):
                raise ValueError("PNG RGB/RGBA sem entrelaçamento, até 768 × 768 pixels.")
            channels = 3 if color == 2 else 4
        elif kind == b"IDAT":
            if data_closed:
                raise ValueError("Blocos PNG fora de ordem.")
            compressed.extend(content)
            seen_data = True
        elif kind == b"IEND":
            if length or not seen_data or end != len(data):
                raise ValueError("Fim PNG inválido.")
            ended = True
        elif kind not in {b"sRGB", b"gAMA", b"cHRM", b"pHYs"}:
            raise ValueError("PNG contém animação/metadados não permitidos. Converta pelo painel.")
        if kind != b"IDAT" and seen_data:
            data_closed = True
        if kind in {b"IHDR", b"IDAT", b"IEND"}:
            chunks.append(data[offset:end])
        offset = end
    if not ended:
        raise ValueError("PNG incompleto.")
    expected = (width * channels + 1) * height
    try:
        decoder = zlib.decompressobj()
        pixels = decoder.decompress(compressed, expected + 1)
        if (
            len(pixels) != expected
            or not decoder.eof
            or decoder.unused_data
            or decoder.unconsumed_tail
        ):
            raise ValueError("Dados PNG excedem ou não correspondem às dimensões.")
        if any(pixels[row * (width * channels + 1)] > 4 for row in range(height)):
            raise ValueError("Filtro PNG inválido.")
    except zlib.error as exc:
        raise ValueError("Dados PNG inválidos.") from exc
    canonical = SIGNATURE + b"".join(chunks)
    return {
        "png": base64.b64encode(canonical).decode("ascii"),
        "sha256": hashlib.sha256(canonical).hexdigest(),
        "width": width,
        "height": height,
        "bytes": len(canonical),
    }
