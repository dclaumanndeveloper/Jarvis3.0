"""Extract the existing PNG payload from the authoritative ICO, without re-encoding."""

import struct
from pathlib import Path

ICONS = Path(__file__).resolve().parents[1] / "apps" / "desktop" / "src-tauri" / "icons"


def main() -> None:
    data = (ICONS / "icon.ico").read_bytes()
    if len(data) < 6 or len(data) > 2 * 1024 * 1024:
        raise ValueError("Unexpected ICO size")
    reserved, kind, count = struct.unpack_from("<HHH", data)
    if reserved or kind != 1 or not 1 <= count <= 32 or len(data) < 6 + count * 16:
        raise ValueError("Invalid ICO directory")
    candidates = []
    for index in range(count):
        width, height, _, _, _, _, size, offset = struct.unpack_from(
            "<BBBBHHII", data, 6 + index * 16
        )
        if offset < 6 + count * 16 or offset + size > len(data):
            raise ValueError("Invalid ICO entry bounds")
        payload = data[offset : offset + size]
        if payload.startswith(b"\x89PNG\r\n\x1a\n"):
            candidates.append(((width or 256) * (height or 256), payload))
    if not candidates:
        raise ValueError("ICO has no embedded PNG; no conversion attempted")
    payload = max(candidates, key=lambda entry: entry[0])[1]
    target = ICONS / "icon.png"
    if target.exists() and target.read_bytes() != payload:
        raise ValueError("Existing PNG differs; refusing to overwrite it")
    target.write_bytes(payload)
    print("icon.png extracted byte-for-byte from icon.ico")


if __name__ == "__main__":
    main()
