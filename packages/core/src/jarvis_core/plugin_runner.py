"""Starts the plugin worker: minimal environment, temporary work folder, hard deadline, bounded output.

Operating-system layers added around the worker's own audit hook and resource limits:

* **Linux**: when the plugin did not declare ``network`` and unprivileged user namespaces work, the
  worker runs in a new, empty network namespace (``unshare --net --map-root-user``): no interface but
  an unconfigured loopback, so no connection can leave even if the audit hook were bypassed.
* **Windows**: the worker is placed in a Job Object that kills it when the job closes, limits it to one
  process unless ``run_programs`` was declared, caps its memory at 1 GiB and blocks clipboard, desktop,
  global atoms, other processes' windows and system settings.
"""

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
MEMORY_LIMIT = 1024 * 1024 * 1024
_NAMESPACE = {}
OUTPUT_LIMIT = 64 * 1024
MODULE = "jarvis_core.plugin_worker"
# Run as an isolated script (-I: no PYTHONPATH, user site or script folder on sys.path) so the worker
# never imports the jarvis_core package and starts with no process, ctypes or socket modules loaded.
WORKER = Path(__file__).with_name("plugin_worker.py")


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


def network_namespace(permissions):
    """The command prefix for an empty network namespace on Linux, or [] when not used or not available."""
    if sys.platform != "linux" or "network" in permissions:
        return []
    if "prefix" not in _NAMESPACE:
        unshare = shutil.which("unshare")
        prefix = [unshare, "--net", "--map-root-user", "--"] if unshare else []
        if prefix:
            try:
                probe = subprocess.run([*prefix, "true"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, timeout=5, check=False)
                prefix = prefix if probe.returncode == 0 else []
            except (OSError, subprocess.SubprocessError):
                prefix = []
        _NAMESPACE["prefix"] = prefix
    return list(_NAMESPACE["prefix"])


def windows_job(process, permissions):
    """Put the worker in a restrictive Job Object; returns the job handle (close it to kill) or None."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD),
        ]

    class Counters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class Extended(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", Basic), ("IoInfo", Counters), ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        return None
    limits = Extended()
    flags = 0x2000 | 0x400 | 0x100  # KILL_ON_JOB_CLOSE | DIE_ON_UNHANDLED_EXCEPTION | PROCESS_MEMORY
    if "run_programs" not in permissions:
        flags |= 0x8  # ACTIVE_PROCESS
        limits.BasicLimitInformation.ActiveProcessLimit = 1
    limits.BasicLimitInformation.LimitFlags = flags
    limits.ProcessMemoryLimit = MEMORY_LIMIT
    ui = wintypes.DWORD(0xFF)  # clipboard, desktop, display, exit, atoms, handles, system parameters
    ok = (
        kernel32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
        and kernel32.SetInformationJobObject(job, 4, ctypes.byref(ui), ctypes.sizeof(ui))
        and kernel32.AssignProcessToJobObject(job, wintypes.HANDLE(int(process._handle)))
    )
    if not ok:
        kernel32.CloseHandle(job)
        return None
    return job


def _close_job(job):
    if job is not None and sys.platform == "win32":
        import ctypes

        ctypes.WinDLL("kernel32").CloseHandle(job)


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
    prefix, job = network_namespace(permissions), None
    layers = ["audit_hook"] + (["resource_limits"] if sys.platform != "win32" else []) + (["network_namespace"] if prefix else [])
    try:
        process = subprocess.Popen(
            [*prefix, getattr(sys, "_base_executable", sys.executable) if sys.platform == "win32" else sys.executable, "-I", str(WORKER)], cwd=workdir, env=environment(workdir), stdin=subprocess.PIPE,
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

        job = windows_job(process, permissions)
        if job is not None:
            layers.append("job_object")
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
        _close_job(job)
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
        "isolation": layers,
    }
