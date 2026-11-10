"""One bounded calendar operation; secrets travel only over private stdin/stdout."""

import json
import os
import sys
from pathlib import Path
from threading import Timer

from .calendar_providers import execute


def main():
    Timer(22, lambda: os._exit(124)).start()
    try:
        raw = sys.stdin.buffer.read(65537)
        if len(raw) > 65536:
            raise ValueError("Entrada excessiva.")
        value = json.loads(raw)
        if value.get("kind") == "vault":
            from .calendar_auth import CalendarVault

            vault = CalendarVault(Path(value["workspace"]))
            provider = value["provider"]
            if value["action"] == "probe":
                vault.backend()
                result = {"verified": True}
            elif value["action"] == "load":
                result = {"connection": vault.load(provider)}
            elif value["action"] == "save":
                vault.save(provider, value["connection"])
                result = {"verified": True}
            elif value["action"] == "forget":
                vault.forget(provider)
                result = {"verified": True}
            else:
                raise ValueError("Ação de cofre inválida.")
        else:
            result = execute(value)
        output = {"ok": True, **result}
    except Exception:
        output = {
            "ok": False,
            "error": "Operação não confirmada; confira conta/calendário antes de repetir.",
        }
    sys.stdout.write(json.dumps(output))
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    main()
