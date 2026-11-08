"""One bounded request per subprocess, terminated by the parent on deadline."""

import json
import os
import sys
from threading import Timer

from .web_fetch import retrieve


def main():
    # A killed/restarted core cannot supervise its child. Keep a second
    # deadline in the child itself so an orphan cannot retain a slow socket.
    watchdog = Timer(20, lambda: os._exit(124))
    watchdog.daemon = True
    watchdog.start()
    sent = False

    def mark_sent():
        nonlocal sent
        sent = True

    try:
        request = json.loads(sys.stdin.buffer.read(8193))
        result = retrieve(request, mark_sent)
        output = {"result": result, "sent": sent}
    except Exception as exc:
        # Only deliberate validation messages, never raw socket/provider bodies.
        message = (
            str(exc)[:300]
            if isinstance(exc, ValueError)
            else "Falha de DNS/TLS/rede ou resposta inválida."
        )
        output = {"error": message, "sent": sent}
    try:
        sys.stdout.write(json.dumps(output, ensure_ascii=True))
    finally:
        watchdog.cancel()


if __name__ == "__main__":
    main()
