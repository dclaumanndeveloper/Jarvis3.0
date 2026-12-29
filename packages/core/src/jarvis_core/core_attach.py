"""Arquivo de anexação do core em segundo plano, só para o processo local.

O token fica no arquivo com modo 0600. A interface lê pelo Rust; o JavaScript
nunca recebe URL nem token.
"""

from __future__ import annotations

import json
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

FILE_NAME = "core-attach.json"
MAX_BYTES = 4096


class AttachError(ValueError):
    """Arquivo de anexação ausente, inválido ou core parado."""


def attach_path(data_dir: Path) -> Path:
    path = Path(data_dir)
    if not path.is_absolute():
        raise AttachError("Pasta de dados deve ser absoluta.")
    return path / FILE_NAME


def write_attach(data_dir: Path, url: str, token: str, pid: int) -> Path:
    path = attach_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "url": url,
        "token": token,
        "pid": int(pid),
        "issued_at": datetime.now(timezone.utc).isoformat(),
    }
    temporary = path.with_name(f".{FILE_NAME}.{secrets.token_hex(6)}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(payload, separators=(",", ":")))
        temporary.replace(path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    finally:
        temporary.unlink(missing_ok=True)
    return path


def read_attach(data_dir: Path) -> dict:
    path = attach_path(data_dir)
    if path.is_symlink() or not path.is_file():
        raise AttachError("Core em segundo plano não publicou a conexão.")
    if path.stat().st_size > MAX_BYTES:
        raise AttachError("Arquivo de anexação inválido.")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise AttachError("Arquivo de anexação ilegível.") from exc
    if (
        not isinstance(value, dict)
        or not isinstance(value.get("url"), str)
        or not isinstance(value.get("token"), str)
        or not value["url"].startswith("http://127.0.0.1:")
        or not value["token"]
    ):
        raise AttachError("Arquivo de anexação inválido.")
    return value


def probe(data_dir: Path, *, timeout: float = 1.5) -> dict | None:
    """Devolve o anexo se o core responder em loopback; senão None."""
    try:
        value = read_attach(data_dir)
    except (AttachError, OSError):
        return None
    request = Request(value["url"].rstrip("/") + "/v1/health", method="GET")
    request.add_header("Authorization", "Bearer " + value["token"])
    try:
        with urlopen(request, timeout=timeout) as response:
            if response.status != 200:
                return None
    except (URLError, TimeoutError, OSError, ValueError):
        return None
    return value


def clear_attach(data_dir: Path) -> None:
    path = attach_path(data_dir)
    try:
        if path.is_file() and not path.is_symlink():
            path.unlink()
    except OSError:
        pass
