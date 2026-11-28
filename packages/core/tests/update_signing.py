"""Test-only Ed25519 signing (RFC 8032) to build signed update folders; not used by the core."""

import base64
import hashlib
import json

from jarvis_core.ed25519 import G, L, P, _add, _multiply


def _compress(point):
    x, y, z, _ = point
    inverse = pow(z, P - 2, P)
    x, y = x * inverse % P, y * inverse % P
    return int.to_bytes(y | ((x & 1) << 255), 32, "little")


def keypair(seed: bytes):
    digest = hashlib.sha512(seed).digest()
    scalar = int.from_bytes(digest[:32], "little")
    scalar &= (1 << 254) - 8
    scalar |= 1 << 254
    public = _compress(_multiply(scalar, G))
    return scalar, digest[32:], public


def sign(seed: bytes, message: bytes) -> bytes:
    scalar, prefix, public = keypair(seed)
    r = int.from_bytes(hashlib.sha512(prefix + message).digest(), "little") % L
    point_r = _compress(_multiply(r, G))
    k = int.from_bytes(hashlib.sha512(point_r + public + message).digest(), "little") % L
    return point_r + int.to_bytes((r + k * scalar) % L, 32, "little")


def public_key(seed: bytes) -> bytes:
    return keypair(seed)[2]


def signed_folder(
    folder,
    *,
    seed=b"\x01" * 32,
    version="0.2.0",
    installer=b"MZ instalador de teste",
    name="Jarvis3-setup.exe",
    **overrides,
):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(installer)
    manifest = {
        "app": "jarvis3",
        "version": version,
        "file": name,
        "size": len(installer),
        "sha256": hashlib.sha256(installer).hexdigest(),
        "notes": "Versão de teste.",
        **overrides,
    }
    raw = json.dumps(manifest, ensure_ascii=False).encode()
    (folder / "update.json").write_bytes(raw)
    (folder / "update.json.sig").write_text(base64.b64encode(sign(seed, raw)).decode())
    return folder


_ = _add  # re-exported for clarity of the helper's dependencies
