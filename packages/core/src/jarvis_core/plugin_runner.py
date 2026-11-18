"""Starts the plugin worker: minimal environment, temporary work folder, hard deadline, bounded output."""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from .developer_run import _kill_tree

TIMEOUT = 15
OUTPUT_LIMIT = 64 * 1024
MODULE = "jarvis_core.plugin_worker"


def environment(workdir: str) -> dict[str, str]:
    keep = ("PATH", "SystemRoot", "SYSTEMROOT", "COMSPEC", "PATHEXT", "LANG")
    env = {key: os.environ[key] for key in keep if key in os.environ}
    env.update(
        PYTHONPATH=str(Path(__file__).resolve().parents[1]),
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
        TMP=workdir,
        TEMP=workdir,
        TMPDIR=workdir,
        JARVIS_PLUGIN="1",
    )
    return env


def run_plugin(data_dir, name, command, source, arguments, permissions, *, timeout=TIMEOUT) -> dict:
    """Run one command. Returns a dict; raises OSError only if the worker could not be started."""
    base = Path(data_dir) / "plugin_work"
    base.mkdir(parents=True, exist_ok=True)
    workdir = tempfile.mkdtemp(prefix=name + "_", dir=base)
    marker = secrets.token_hex(16) + ":"
    request = {
        "name": name, "command": command, "source": source, "arguments": arguments,
        "permissions": list(permissions), "workdir": workdir, "marker": marker,
    }
    options = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
        if sys.platform == "win32"
        else {"start_new_session": True}
    )
    started = time.monotonic()
    chunks, size, truncated = [], 0, False
    try:
        process = subprocess.Popen(
            [sys.executable, "-m", MODULE], cwd=workdir, env=environment(workdir), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, shell=False, **options,
        )

        def feed():
            try:
                process.stdin.write(json.dumps(request, ensure_ascii=False).encode("utf-8"))
                process.stdin.close()
            except OSError:
                pass

        def drain():
            nonlocal size, truncated
            for block in iter(lambda: process.stdout.read(8192), b""):
                if size < OUTPUT_LIMIT:
                    chunks.append(block[: OUTPUT_LIMIT - size])
                else:
                    truncated = True
                size += len(block)

        threads = [threading.Thread(target=feed, daemon=True), threading.Thread(target=drain, daemon=True)]
        for thread in threads:
            thread.start()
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
        for thread in threads:
            thread.join(timeout=5)
        try:
            process.stdout.close()
        except OSError:
            pass
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    outcome = None
    for line in reversed(b"".join(chunks).decode("utf-8", "replace").splitlines()):
        if line.startswith(marker):
            try:
                value = json.loads(line[len(marker):])
            except ValueError:
                break
            if isinstance(value, dict) and isinstance(value.get("ok"), bool):
                outcome = value
            break
    return {
        "timed_out": timed_out,
        "seconds": round(time.monotonic() - started, 1),
        "exit_code": None if timed_out else process.returncode,
        "outcome": outcome,
        "truncated": truncated,
    }
