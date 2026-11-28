"""Run one approved plugin command inside a disposable Windows Sandbox VM (phase 15.11).

Windows Sandbox is a Hyper-V virtual machine that starts clean and is deleted when it closes. The
plugin runs there with the same worker (and the same audit hook) as on the host, plus the VM:

- Networking is disabled unless the plugin declared ``network``.
- Clipboard, printers, GPU, microphone and camera are disabled; Protected Client is on.
- Only three host folders are visible: the Python installation (read-only), an input folder with
  the worker, the request and nothing else (read-only), and an empty output folder for the result.
  Anything the plugin writes inside the VM disappears with it.
- One sandbox at a time: if Windows Sandbox is already open, nothing runs. The run has a total
  deadline (boot included); on timeout the sandbox is closed and the receipt is uncertain.

Requires Windows 10/11 Pro, Enterprise or Education with the "Windows Sandbox" feature turned on,
which is the user's own decision; the app only detects it. Not validated on real Windows yet.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from xml.sax.saxutils import escape

from .plugin_runner import WORKER

VM_TIMEOUT = 180
MEMORY_MB = 2048
INSIDE = r"C:\Jarvis"
SANDBOX_IMAGES = (
    "WindowsSandbox.exe",
    "WindowsSandboxClient.exe",
    "WindowsSandboxRemoteSession.exe",
)


def sandbox_executable(system_root=None):
    root = Path(system_root or os.environ.get("SystemRoot", r"C:\Windows"))
    return root / "System32" / "WindowsSandbox.exe"


def available(*, platform=sys.platform, system_root=None):
    return platform == "win32" and sandbox_executable(system_root).is_file()


def config(python_dir, input_dir, output_dir, permissions):
    """The .wsb file: three mapped folders, everything optional switched off, one logon command."""
    command = (
        f'cmd.exe /c "set PYTHONDONTWRITEBYTECODE=1&& set PYTHONUTF8=1&& '
        f"mkdir {INSIDE}\\work & cd /d {INSIDE}\\work && "
        f"{INSIDE}\\python\\python.exe -I {INSIDE}\\in\\plugin_worker.py "
        f"< {INSIDE}\\in\\request.json > {INSIDE}\\out\\result.txt & "
        f'echo done> {INSIDE}\\out\\done.txt & shutdown /s /t 0"'
    )

    def folder(host, inside, read_only):
        return (
            "<MappedFolder>"
            f"<HostFolder>{escape(str(host))}</HostFolder>"
            f"<SandboxFolder>{escape(inside)}</SandboxFolder>"
            f"<ReadOnly>{'true' if read_only else 'false'}</ReadOnly>"
            "</MappedFolder>"
        )

    return (
        "<Configuration>"
        f"<Networking>{'Default' if 'network' in permissions else 'Disable'}</Networking>"
        "<vGPU>Disable</vGPU><AudioInput>Disable</AudioInput><VideoInput>Disable</VideoInput>"
        "<ClipboardRedirection>Disable</ClipboardRedirection>"
        "<PrinterRedirection>Disable</PrinterRedirection><ProtectedClient>Enable</ProtectedClient>"
        f"<MemoryInMB>{MEMORY_MB}</MemoryInMB>"
        "<MappedFolders>"
        + folder(python_dir, INSIDE + "\\python", True)
        + folder(input_dir, INSIDE + "\\in", True)
        + folder(output_dir, INSIDE + "\\out", False)
        + "</MappedFolders>"
        f"<LogonCommand><Command>{escape(command)}</Command></LogonCommand>"
        "</Configuration>"
    )


def _running_images(run=subprocess.run):
    completed = run(
        ["tasklist", "/FO", "CSV", "/NH"],
        capture_output=True,
        timeout=10,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    text = completed.stdout.decode("utf-8", "replace") if completed.returncode == 0 else ""
    return {line.split('","', 1)[0].strip('"').casefold() for line in text.splitlines() if line}


def _close_sandbox(run=subprocess.run):
    for image in SANDBOX_IMAGES:
        run(
            ["taskkill", "/IM", image, "/T", "/F"],
            capture_output=True,
            timeout=15,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )


def _launch(path):
    return subprocess.Popen(
        [str(sandbox_executable()), str(path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def run_in_sandbox(
    data_dir,
    name,
    command,
    source,
    arguments,
    permissions,
    *,
    timeout=VM_TIMEOUT,
    launch=_launch,
    running=_running_images,
    close=_close_sandbox,
    sleep=time.sleep,
    clock=time.monotonic,
    python_dir=None,
) -> dict:
    """Same result shape as ``plugin_runner.run_plugin``. Raises OSError if the VM cannot start."""
    if {image.casefold() for image in SANDBOX_IMAGES} & running():
        raise OSError("O Windows Sandbox já está aberto; feche-o antes.")
    base = Path(data_dir) / "plugin_work"
    base.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix=name + "_vm_", dir=base))
    input_dir, output_dir = root / "in", root / "out"
    input_dir.mkdir()
    output_dir.mkdir()
    marker = secrets.token_hex(16) + ":"
    request = {
        "name": name,
        "command": command,
        "source": source,
        "arguments": arguments,
        "permissions": list(permissions),
        "workdir": INSIDE + "\\work",
        "marker": marker,
    }
    shutil.copyfile(WORKER, input_dir / "plugin_worker.py")
    (input_dir / "request.json").write_text(
        json.dumps(request, ensure_ascii=False), encoding="utf-8"
    )
    wsb = root / "plugin.wsb"
    wsb.write_text(
        config(Path(python_dir or sys.base_prefix), input_dir, output_dir, permissions),
        encoding="utf-8",
    )
    started = clock()
    layers = ["windows_sandbox_vm", "audit_hook"] + (
        ["network_disabled"] if "network" not in permissions else []
    )
    timed_out, process = False, None
    try:
        process = launch(wsb)
        while not (output_dir / "done.txt").exists():
            if clock() - started >= timeout:
                timed_out = True
                break
            sleep(1)
        text = ""
        result = output_dir / "result.txt"
        if result.exists() and not result.is_symlink():
            text = result.read_bytes()[: 64 * 1024 + 1].decode("utf-8", "replace")
    finally:
        close()
        if process is not None and process.poll() is None:
            process.kill()
        shutil.rmtree(root, ignore_errors=True)
    outcome = None
    for line in reversed(text.splitlines()):
        if line.startswith(marker):
            try:
                value = json.loads(line[len(marker) :])
            except ValueError:
                break
            if isinstance(value, dict) and isinstance(value.get("ok"), bool):
                outcome = value
            break
    return {
        "timed_out": timed_out,
        "seconds": round(clock() - started, 1),
        "exit_code": None,
        "outcome": None if timed_out else outcome,
        "truncated": len(text) > 64 * 1024,
        "isolation": layers,
    }
