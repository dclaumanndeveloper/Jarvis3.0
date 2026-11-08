"""One bounded request per subprocess, terminated by the parent on deadline."""

import json
import sys

from .web_fetch import retrieve


def main():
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
    sys.stdout.write(json.dumps(output, ensure_ascii=True))


if __name__ == "__main__":
    main()
