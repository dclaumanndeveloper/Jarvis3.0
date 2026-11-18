"""Starts the Earth-panel worker: one layer per subprocess, minimal environment, hard deadline."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

TIMEOUT = 25
OUTPUT_LIMIT = 1_500_000
MODULE = "jarvis_core.geo_worker"


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


IMAGE_OUTPUT_LIMIT = 3_200_000


def _worker(request, limit, timeout):
    keep = ("PATH", "SystemRoot", "SYSTEMROOT", "COMSPEC", "PATHEXT", "LANG", "TEMP", "TMP", "TMPDIR")
    env = {key: os.environ[key] for key in keep if key in os.environ}
    env.update(PYTHONPATH=str(Path(__file__).resolve().parents[1]), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    options = (
        {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {"start_new_session": True}
    )
    try:
        completed = subprocess.run(
            [sys.executable, "-m", MODULE], input=json.dumps(request).encode(), capture_output=True,
            timeout=timeout, env=env, shell=False, check=False, **options,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("A fonte excedeu o prazo.") from None
    except OSError:
        raise ValueError("Não foi possível iniciar a consulta.") from None
    if completed.returncode != 0 or len(completed.stdout) > limit:
        raise ValueError("A consulta terminou sem resposta válida.")
    try:
        value = json.loads(completed.stdout)
    except ValueError:
        raise ValueError("Resposta inválida.") from None
    if not isinstance(value, dict):
        raise ValueError("Resposta inválida.")
    return value


def run_image(camera_id, *, timeout=TIMEOUT):
    """Fetch one still image in a subprocess; returns bytes. Raises ValueError with a safe message."""
    value = _worker({"image": camera_id}, IMAGE_OUTPUT_LIMIT, timeout)
    encoded = value.get("image_base64")
    if not isinstance(encoded, str):
        raise ValueError(str(value.get("error", "Resposta inválida."))[:200])
    try:
        return base64.b64decode(encoded, validate=True)
    except ValueError:
        raise ValueError("Resposta inválida.") from None


def run_layer(layer, latitude, longitude, now, *, timeout=TIMEOUT):
    """Fetch and parse one layer in a subprocess. Raises ValueError with a safe message on failure."""
    request = {"layer": layer, "latitude": latitude, "longitude": longitude, "now": now}
    value = _worker(request, OUTPUT_LIMIT, timeout)
    if not isinstance(value.get("contacts"), list):
        raise ValueError(str(value.get("error", "Resposta inválida."))[:200])
    return value["contacts"]
