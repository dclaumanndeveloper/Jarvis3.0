#!/usr/bin/env python3
"""Gera, instala e usa chaves Ed25519 de atualização na máquina do dono.

Não execute isto para gravar a chave privada no repositório. A privada fica só
no caminho que você escolher, fora do Git. O programa só precisa da pública em
``packages/core/src/jarvis_core/update_keys.json``.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "packages" / "core" / "src"
sys.path.insert(0, str(CORE))

from jarvis_core.ed25519 import G, L, P, _multiply  # noqa: E402

KEYS_FILE = CORE / "jarvis_core" / "update_keys.json"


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


def cmd_generate(private_path: Path, key_id: str) -> int:
    if private_path.exists():
        print(f"Recusado: {private_path} já existe. Escolha outro caminho.", file=sys.stderr)
        return 1
    if not re_key_id(key_id):
        print("Identificador da chave: 1 a 40 caracteres [a-z0-9-].", file=sys.stderr)
        return 1
    seed = secrets.token_bytes(32)
    private_path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    descriptor = os.open(private_path, flags, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(
            {
                "id": key_id,
                "seed": base64.b64encode(seed).decode(),
                "warning": "Chave privada. Não copie para o Git, backup público ou chat.",
            },
            stream,
        )
        stream.write("\n")
    public = base64.b64encode(public_key(seed)).decode()
    print("Chave privada gravada só neste arquivo (modo 0600 quando o sistema permite).")
    print(f"id: {key_id}")
    print(f"public_key: {public}")
    print("Próximo passo: python scripts/update_keys.py install --id ID --public-key CHAVE")
    return 0


def re_key_id(value: str) -> bool:
    import re

    return bool(re.fullmatch(r"[a-z0-9-]{1,40}", value))


def cmd_install(key_id: str, public_b64: str) -> int:
    if not re_key_id(key_id):
        print("Identificador da chave inválido.", file=sys.stderr)
        return 1
    try:
        raw = base64.b64decode(public_b64, validate=True)
    except (ValueError, TypeError):
        print("Chave pública inválida.", file=sys.stderr)
        return 1
    if len(raw) != 32:
        print("A chave pública Ed25519 tem 32 bytes.", file=sys.stderr)
        return 1
    data = {"keys": []}
    if KEYS_FILE.exists():
        data = json.loads(KEYS_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
            print("update_keys.json inválido.", file=sys.stderr)
            return 1
    keys = [item for item in data["keys"] if isinstance(item, dict) and item.get("id") != key_id]
    keys.append({"id": key_id, "public_key": public_b64})
    KEYS_FILE.write_text(json.dumps({"keys": keys}, indent=2) + "\n", encoding="utf-8")
    print(f"Chave pública {key_id} fixada em {KEYS_FILE.relative_to(ROOT)}.")
    print("Revise o diff e publique só a chave pública. A privada permanece fora do repositório.")
    return 0


def cmd_sign(private_path: Path, manifest: Path, signature: Path) -> int:
    payload = json.loads(private_path.read_text(encoding="utf-8"))
    seed = base64.b64decode(payload["seed"], validate=True)
    if len(seed) != 32:
        print("Arquivo de chave privada inválido.", file=sys.stderr)
        return 1
    raw = manifest.read_bytes()
    signature.write_text(base64.b64encode(sign(seed, raw)).decode() + "\n", encoding="utf-8")
    print(f"Assinatura gravada em {signature}.")
    return 0


def cmd_manifest(folder: Path, version: str, installer: Path, notes: str) -> int:
    data = installer.read_bytes()
    manifest = {
        "app": "jarvis3",
        "version": version,
        "file": installer.name,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "notes": notes[:500],
    }
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "update.json"
    target.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    dest = folder / installer.name
    if dest.resolve() != installer.resolve():
        dest.write_bytes(data)
    print(f"Manifesto gravado em {target}.")
    print("Assine com: python scripts/update_keys.py sign --private CAMINHO --manifest update.json")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate", help="Gera o par na sua máquina")
    gen.add_argument(
        "--private", required=True, help="Caminho fora do repositório para a chave privada"
    )
    gen.add_argument("--id", default="owner-1")
    inst = sub.add_parser("install", help="Fixa só a chave pública no programa")
    inst.add_argument("--id", required=True)
    inst.add_argument("--public-key", required=True)
    sig = sub.add_parser("sign", help="Assina update.json com a chave privada local")
    sig.add_argument("--private", required=True)
    sig.add_argument("--manifest", required=True)
    sig.add_argument("--signature", default="")
    man = sub.add_parser("manifest", help="Monta update.json a partir do instalador")
    man.add_argument("--folder", required=True)
    man.add_argument("--version", required=True)
    man.add_argument("--installer", required=True)
    man.add_argument("--notes", default="")
    args = parser.parse_args()
    if args.command == "generate":
        return cmd_generate(Path(args.private).expanduser().resolve(), args.id)
    if args.command == "install":
        return cmd_install(args.id, args.public_key)
    if args.command == "sign":
        manifest = Path(args.manifest)
        signature = (
            Path(args.signature)
            if args.signature
            else manifest.parent / "update.json.sig"
        )
        return cmd_sign(Path(args.private), manifest, signature)
    return cmd_manifest(Path(args.folder), args.version, Path(args.installer), args.notes)


if __name__ == "__main__":
    raise SystemExit(main())
