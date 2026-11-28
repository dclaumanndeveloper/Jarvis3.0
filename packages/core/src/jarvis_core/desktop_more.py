"""More reviewed computer control on Windows (phase 15.6).

- Close packaged (Store) apps: their windows belong to ``ApplicationFrameHost.exe``; a frame is
  closed only when one of its child windows belongs to the app's own process. Graceful
  ``WM_CLOSE`` only, never a forced kill.
- Open an app listed in the Start menu by its exact name. The list comes from ``Get-StartApps``
  (fixed System32 PowerShell, fixed command, no input in the command line); shells, script hosts,
  installers and admin consoles are never offered. The opening goes through
  ``shell:AppsFolder\\<AppID>``, with the AppID found again just before it opens.
- Open a site in a chosen browser: the executable comes from a fixed list and Windows resolves it
  through App Paths; the HTTPS address is the only argument and must be free of quotes and spaces.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

# Spoken name -> the app's own process inside ApplicationFrameHost.
CLOSABLE_PACKAGED = {
    "calculadora": "CalculatorApp.exe",
    "câmera": "WindowsCamera.exe",
    "camera": "WindowsCamera.exe",
    "configurações": "SystemSettings.exe",
    "configuracoes": "SystemSettings.exe",
    "fotos": "Microsoft.Photos.exe",
}
FRAME_HOST = "ApplicationFrameHost.exe"

BROWSERS = {
    "chrome": ("Google Chrome", "chrome.exe"),
    "edge": ("Microsoft Edge", "msedge.exe"),
    "firefox": ("Mozilla Firefox", "firefox.exe"),
    "brave": ("Brave", "brave.exe"),
    "opera": ("Opera", "opera.exe"),
}

# Never offered from the Start menu: shells, script hosts, installers and admin consoles.
BLOCKED_IMAGES = frozenset(
    "cmd.exe powershell.exe powershell_ise.exe pwsh.exe wt.exe regedit.exe regedt32.exe mmc.exe "
    "msiexec.exe wscript.exe cscript.exe mshta.exe rundll32.exe control.exe taskmgr.exe "
    "msconfig.exe gpedit.msc secpol.msc compmgmt.msc devmgmt.msc diskmgmt.msc services.msc "
    "eventvwr.msc lusrmgr.msc".split()
)
BLOCKED_WORDS = (
    "powershell",
    "prompt de comando",
    "command prompt",
    "terminal",
    "editor do registro",
    "registry editor",
    "desinstalar",
    "uninstall",
    "gerenciamento do computador",
    "computer management",
    "política de grupo",
    "group policy",
    "executar",
)
APP_ID = re.compile(r"[A-Za-z0-9_.!{}\\ ()+&,'~#@$-]{1,260}")
URL_ARGUMENT = re.compile(r"https://[^\s\"'<>^`{}|\\]{1,490}")
MAX_MATCHES = 5


def valid_app_id(app_id):
    if not isinstance(app_id, str) or ".." in app_id:
        return False
    body = app_id[2:] if re.match(r"^[A-Za-z]:\\", app_id) else app_id
    return APP_ID.fullmatch(body) is not None


def blocked(name, app_id):
    image = app_id.replace("/", "\\").rsplit("\\", 1)[-1].casefold()
    lowered = name.casefold()
    return image in BLOCKED_IMAGES or any(word in lowered for word in BLOCKED_WORDS)


def start_matches(entries, query):
    """Exact name match first; otherwise up to five names that contain the query."""
    wanted = " ".join(str(query).split()).casefold()
    if not 1 <= len(wanted) <= 120:
        raise ValueError("Informe o nome do aplicativo do menu Iniciar (até 120 caracteres).")
    allowed = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name, app_id = entry.get("Name"), entry.get("AppID")
        if not isinstance(name, str) or not 1 <= len(name) <= 200 or not valid_app_id(app_id):
            continue
        if blocked(name, app_id):
            continue
        allowed.append({"name": name, "app_id": app_id})
    exact = [item for item in allowed if " ".join(item["name"].split()).casefold() == wanted]
    if exact:
        return exact[:MAX_MATCHES], True
    partial = [item for item in allowed if wanted in item["name"].casefold()]
    return partial[:MAX_MATCHES], False


def url_argument(url):
    if not isinstance(url, str) or not URL_ARGUMENT.fullmatch(url):
        raise ValueError("Endereço inválido para abrir em outro navegador.")
    return url


# --- Windows-only parts, run inside the desktop worker ---


def _powershell(system_root=None):
    root = Path(system_root or os.environ.get("SystemRoot", r"C:\Windows"))
    return root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"


def start_apps(*, run=subprocess.run, system_root=None):
    """``Get-StartApps`` as a list of ``{Name, AppID}``; read only."""
    executable = _powershell(system_root)
    completed = run(
        [
            str(executable),
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress",
        ],
        capture_output=True,
        timeout=8,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if completed.returncode != 0 or len(completed.stdout) > 2 * 1024 * 1024:
        raise OSError("Get-StartApps")
    data = json.loads(completed.stdout.decode("utf-8", "replace") or "[]")
    return [data] if isinstance(data, dict) else data if isinstance(data, list) else []


def _child_images(hwnd):
    """Process images of a frame's child windows (the hosted app's CoreWindow)."""
    import ctypes
    from ctypes import wintypes

    user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    images = set()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(child, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(child, ctypes.byref(pid))
        handle = kernel32.OpenProcess(0x1000, False, pid.value)
        if handle:
            try:
                size = wintypes.DWORD(1024)
                buffer = ctypes.create_unicode_buffer(1024)
                if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                    images.add(os.path.basename(buffer.value).casefold())
            finally:
                kernel32.CloseHandle(handle)
        return True

    user32.EnumChildWindows(hwnd, visit, 0)
    return images


def packaged_windows(image, *, windows, children=_child_images):
    """Frames hosting ``image``, plus any top-level window of ``image`` itself."""
    wanted = image.casefold()
    frames = [hwnd for hwnd in windows(FRAME_HOST) if wanted in children(hwnd)]
    return frames + [hwnd for hwnd in windows(image) if hwnd not in frames]


def close_packaged(image, *, windows, post, sleep, children=_child_images, polls=6, mark=None):
    handles = packaged_windows(image, windows=windows, children=children)
    if not handles:
        return {"ok": True, "windows": 0, "remaining": 0}
    if mark is not None:
        mark()
    for hwnd in handles:
        post(hwnd)
    remaining = len(packaged_windows(image, windows=windows, children=children))
    for _ in range(polls):
        if not remaining:
            break
        sleep(0.5)
        remaining = len(packaged_windows(image, windows=windows, children=children))
    return {"ok": True, "windows": len(handles), "remaining": min(remaining, len(handles))}
