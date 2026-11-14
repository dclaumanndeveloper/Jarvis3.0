"""One bounded Windows opening per subprocess; fixed targets, no shell.

The parent kills this process on deadline. Only ``os.startfile`` is used: it
asks Windows to open a folder, a document, an HTTPS address or one listed
application. No command line, arguments or verb come from the request.
"""

import json
import os
import sys
from pathlib import Path

from .desktop import APPS, FOLDERS, safe_download, site_url, user_folder

_STATE = {"applied": False}


def target(value):
    """Revalidate the parent's request and resolve the one thing to open."""
    if not isinstance(value, dict):
        raise ValueError("Pedido inválido.")
    action = value.get("action")
    if action == "open_folder" and set(value) == {"action", "folder"}:
        if isinstance(value["folder"], str) and value["folder"] in FOLDERS:
            return str(user_folder(value["folder"]))
    if action == "open_download" and set(value) == {"action", "name"}:
        return str(safe_download(user_folder("downloads"), value["name"]))
    if action == "open_site" and set(value) == {"action", "url"}:
        url = value["url"]
        if isinstance(url, str) and "://" in url and site_url(url) == url:
            return url
    if action == "open_app" and set(value) == {"action", "app"}:
        if isinstance(value["app"], str) and value["app"] in APPS:
            kind, name = APPS[value["app"]]
            if kind != "system":
                return name
            path = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / name
            if path.is_file():
                return str(path)
    raise ValueError("Pedido inválido.")


def operate(value):
    if sys.platform != "win32":
        raise OSError("Windows")
    resolved = target(value)
    _STATE["applied"] = True
    try:
        os.startfile(resolved)
    except OSError:
        # ShellExecute reports the failure before anything is shown.
        _STATE["applied"] = False
        raise
    return {"ok": True}


def main():
    try:
        print(json.dumps(operate(json.loads(sys.stdin.buffer.read(4097)))))
    except Exception:
        # No paths, file names or native diagnostics in the output.
        print(json.dumps({"ok": False, "applied": _STATE["applied"]}))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
