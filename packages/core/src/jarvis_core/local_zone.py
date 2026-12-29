"""Fuso IANA do computador, sem dado pessoal."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def local_zone_name() -> str:
    """Devolve um fuso IANA válido; cai em UTC se o sistema não informar um."""
    candidates: list[str] = []
    env = os.environ.get("TZ", "").strip()
    if env and not env.startswith(":") and ".." not in env:
        candidates.append(env.lstrip(":"))
    try:
        local = datetime.now().astimezone().tzinfo
        key = getattr(local, "key", None)
        if isinstance(key, str) and key:
            candidates.append(key)
    except (OSError, ValueError, TypeError):
        pass
    for path in (Path("/etc/timezone"), Path("/etc/localtime")):
        try:
            if path == Path("/etc/timezone") and path.is_file():
                text = path.read_text(encoding="utf-8").strip()
                if text:
                    candidates.append(text)
            elif path.is_symlink():
                target = os.readlink(path)
                marker = "zoneinfo/"
                if marker in target:
                    candidates.append(target.split(marker, 1)[1])
        except OSError:
            continue
    for name in candidates:
        try:
            ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError, KeyError):
            continue
        return name
    return "UTC"
