"""Bounded pytest run inside a developer copy.

Running tests executes code from the repository (tests, conftest, plugins). It therefore only
happens after its own reviewed confirmation, with a minimal environment (no credentials), no
shell, a hard deadline that kills the whole process tree, and bounded output.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

TIMEOUT = 120
OUTPUT_LIMIT = 256 * 1024
KEEP_TAIL = 64 * 1024
PYTHON_NAME = re.compile(r"python[0-9.]*(\.exe)?", re.IGNORECASE)
TARGET_CHARS = re.compile(r"[A-Za-z0-9_./ -]+")


class RunError(ValueError):
    """User-facing, safe message."""


def clean_python(value, forbidden: list[Path]) -> str:
    candidate = sys.executable if value in (None, "") else value
    if not isinstance(candidate, str) or not 1 <= len(candidate) <= 1024 or "\0" in candidate:
        raise RunError("Informe o caminho absoluto de um interpretador Python.")
    path = Path(candidate)
    if not path.is_absolute() or not PYTHON_NAME.fullmatch(path.name) or not path.is_file():
        raise RunError("O interpretador deve ser um arquivo python absoluto existente.")
    resolved = path.resolve()
    for folder in forbidden:
        try:
            resolved.relative_to(folder.resolve())
        except ValueError:
            continue
        raise RunError("O interpretador não pode ficar dentro da cópia.")
    return str(path)


def clean_target(worktree: Path, value) -> str:
    """Optional file or folder of tests, relative to the copy, no links, never an option."""
    if value in (None, ""):
        return ""
    if not isinstance(value, str) or not 1 <= len(value) <= 200 or not TARGET_CHARS.fullmatch(value.replace("\\", "/")):
        raise RunError("Alvo de testes inválido.")
    text = value.replace("\\", "/")
    parts = text.split("/")
    for part in parts:
        if part in {"", ".", ".."} or part.startswith("-") or part.casefold() == ".git":
            raise RunError("Alvo de testes inválido.")
    current = worktree
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise RunError("Links simbólicos não são aceitos.")
    if not current.exists():
        raise RunError("O alvo de testes não existe na cópia.")
    return text


def environment() -> dict[str, str]:
    keep = ("PATH", "SystemRoot", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "COMSPEC", "PATHEXT", "LANG")
    env = {key: os.environ[key] for key in keep if key in os.environ}
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1", CI="1")
    return env


def _kill_tree(process: subprocess.Popen) -> None:
    try:
        if sys.platform == "win32":
            root = os.environ.get("SystemRoot") or os.environ.get("SYSTEMROOT") or r"C:\Windows"
            subprocess.run(
                [str(Path(root) / "System32" / "taskkill.exe"), "/T", "/F", "/PID", str(process.pid)],
                capture_output=True, timeout=15, check=False, stdin=subprocess.DEVNULL,
            )
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        process.kill()
    except OSError:
        pass


def run_pytest(worktree: Path, python: str, target: str, *, timeout: float = TIMEOUT) -> dict:
    command = [python, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    if target:
        command.append(target)
    options = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
        if sys.platform == "win32"
        else {"start_new_session": True}
    )
    started = time.monotonic()
    try:
        process = subprocess.Popen(
            command, cwd=str(worktree), env=environment(), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, shell=False, **options,
        )
    except OSError:
        raise RunError("Não foi possível iniciar o interpretador.") from None
    chunks, size, truncated = [], 0, False

    def drain():
        nonlocal size, truncated
        for block in iter(lambda: process.stdout.read(8192), b""):
            if size < OUTPUT_LIMIT:
                chunks.append(block[: OUTPUT_LIMIT - size])
            else:
                truncated = True
            size += len(block)
            if size > OUTPUT_LIMIT:
                truncated = True

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    timed_out = False
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(process)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
    finally:
        if process.poll() is None:
            _kill_tree(process)
    reader.join(timeout=5)
    try:
        process.stdout.close()
    except OSError:
        pass
    output = b"".join(chunks).decode("utf-8", "replace")
    if len(output) > KEEP_TAIL:
        output, truncated = output[-KEEP_TAIL:], True
    return {
        "exit_code": None if timed_out else process.returncode,
        "timed_out": timed_out,
        "seconds": round(time.monotonic() - started, 1),
        "truncated": truncated,
        "output": output,
    }
