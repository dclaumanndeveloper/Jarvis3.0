"""Profile password: an scrypt hash in the profile catalog, never the password (Phase 13b).

Run as ``python -m jarvis_core.profile_auth`` by the desktop: one JSON request on stdin, one JSON
line on stdout. The password only ever travels on stdin, is never logged, written or echoed, and
the comparison runs in constant time.

* ``{"op": "hash", "password": "..."}`` returns ``{"ok": true, "lock": {...}}``;
* ``{"op": "verify", "password": "...", "lock": {...}}`` returns ``{"ok": true, "match": bool}``.

The lock separates people who share one system account. It is not encryption: the profile's files
stay readable by anyone with access to the account, and removing the lock from ``profiles.json``
by hand removes the password.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import secrets
import sys

N, R, P = 2**15, 8, 1
SALT_BYTES, HASH_BYTES = 16, 32
MAX_MEMORY = 128 * 1024 * 1024
MIN_LENGTH, MAX_LENGTH = 8, 256
MAX_REQUEST = 16 * 1024


class AuthError(ValueError):
    pass


def check_password(password):
    if not isinstance(password, str) or not MIN_LENGTH <= len(password) <= MAX_LENGTH:
        raise AuthError(f"A senha precisa ter de {MIN_LENGTH} a {MAX_LENGTH} caracteres.")
    if any(ord(ch) < 32 for ch in password):
        raise AuthError("A senha não pode ter caracteres de controle.")
    return password.encode("utf-8")


def _derive(password, salt, n):
    return hashlib.scrypt(password, salt=salt, n=n, r=R, p=P, maxmem=MAX_MEMORY, dklen=HASH_BYTES)


def _decode(value, size):
    if not isinstance(value, str) or len(value) > 64:
        raise AuthError("Proteção do perfil inválida.")
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as error:
        raise AuthError("Proteção do perfil inválida.") from error
    if len(raw) != size:
        raise AuthError("Proteção do perfil inválida.")
    return raw


def check_lock(lock):
    if not isinstance(lock, dict) or set(lock) != {"alg", "n", "r", "p", "salt", "hash"}:
        raise AuthError("Proteção do perfil inválida.")
    n = lock["n"]
    if (
        lock["alg"] != "scrypt"
        or type(n) is not int
        or not 2**14 <= n <= 2**20
        or n & (n - 1)
        or lock["r"] != R
        or lock["p"] != P
    ):
        raise AuthError("Proteção do perfil inválida.")
    return n, _decode(lock["salt"], SALT_BYTES), _decode(lock["hash"], HASH_BYTES)


def make_lock(password):
    secret, salt = check_password(password), secrets.token_bytes(SALT_BYTES)
    return {
        "alg": "scrypt",
        "n": N,
        "r": R,
        "p": P,
        "salt": base64.b64encode(salt).decode(),
        "hash": base64.b64encode(_derive(secret, salt, N)).decode(),
    }


def verify(password, lock):
    n, salt, expected = check_lock(lock)
    if not isinstance(password, str) or len(password) > MAX_LENGTH:
        return False
    return hmac.compare_digest(_derive(password.encode("utf-8"), salt, n), expected)


def handle(request):
    if not isinstance(request, dict):
        raise AuthError("Pedido inválido.")
    if request.get("op") == "hash" and set(request) == {"op", "password"}:
        return {"ok": True, "lock": make_lock(request["password"])}
    if request.get("op") == "verify" and set(request) == {"op", "password", "lock"}:
        return {"ok": True, "match": verify(request["password"], request["lock"])}
    raise AuthError("Pedido inválido.")


def main(stdin=None, stdout=None):
    stdin, stdout = stdin or sys.stdin.buffer, stdout or sys.stdout
    try:
        raw = stdin.read(MAX_REQUEST + 1)
        if len(raw) > MAX_REQUEST:
            raise AuthError("Pedido grande demais.")
        result = handle(json.loads(raw))
    except AuthError as error:
        result = {"ok": False, "error": str(error)}
    except (ValueError, UnicodeDecodeError, RecursionError, MemoryError):
        result = {"ok": False, "error": "Pedido inválido."}
    stdout.write(json.dumps(result))
    stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
