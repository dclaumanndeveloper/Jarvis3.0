"""One HTTPS request of a reviewed browser step, in its own process (phase 15.10).

The parent passes method, URL, headers and an urlencoded body on stdin and reads back the status,
the headers it cares about and at most 512 KiB of text. DNS is resolved once, every answer must be
public and the checked address is pinned; no proxy, no redirects (the parent decides), no
compression, text only. Nothing is written to disk; the body (which may hold a password) lives
only in this process's memory.
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import ssl
import sys
from threading import Timer
from urllib.parse import urlsplit, urlunsplit

from .web_fetch import MAX_BYTES, public_address, public_url

KEPT_HEADERS = {"location", "set-cookie", "content-type"}
TEXT_TYPES = {"text/html", "text/plain", "application/xhtml+xml"}


def request(value, mark_sent, *, resolve=socket.getaddrinfo, connect=socket.create_connection):
    method, url = value["method"], public_url(value["url"])
    if method not in {"GET", "POST"}:
        raise ValueError("Método não permitido.")
    parsed = urlsplit(url)
    answers = resolve(parsed.hostname, 443, type=socket.SOCK_STREAM)
    addresses = list(dict.fromkeys(item[4][0] for item in answers))
    if not addresses or any(not public_address(item) for item in addresses):
        raise ValueError("Destino DNS não público; acesso bloqueado.")
    connection = http.client.HTTPSConnection(
        parsed.hostname, timeout=8, context=ssl.create_default_context()
    )
    connection._create_connection = lambda _address, timeout, source_address=None: connect(
        (addresses[0], 443), timeout, source_address
    )
    headers = {
        "User-Agent": "Jarvis3-Browser/1.0",
        "Accept": "text/html, text/plain",
        "Accept-Encoding": "identity",
        "Connection": "close",
    }
    for name, item in value.get("headers", {}).items():
        if name in {"Cookie", "Content-Type", "Referer", "Origin"}:
            headers[name] = item
    body = value.get("body")
    try:
        mark_sent()
        connection.request(
            method,
            urlunsplit(("", "", parsed.path, parsed.query, "")),
            body=body.encode("utf-8") if isinstance(body, str) else None,
            headers=headers,
        )
        response = connection.getresponse()
        kept = [(k.lower(), v) for k, v in response.getheaders() if k.lower() in KEPT_HEADERS]
        if 300 <= response.status < 400:
            return {"status": response.status, "headers": kept[:60], "body": ""}
        if response.getheader("Content-Encoding", "identity").lower() != "identity":
            raise ValueError("Conteúdo comprimido não suportado.")
        kind = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
        if kind not in TEXT_TYPES:
            return {"status": response.status, "headers": kept[:60], "body": "", "binary": True}
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("Página excede 512 KiB; conteúdo descartado.")
        return {
            "status": response.status,
            "headers": kept[:60],
            "body": raw.decode("utf-8", "replace"),
        }
    finally:
        connection.close()


def main():
    watchdog = Timer(25, lambda: os._exit(124))
    watchdog.daemon = True
    watchdog.start()
    sent = False

    def mark_sent():
        nonlocal sent
        sent = True

    try:
        value = json.loads(sys.stdin.buffer.read(64 * 1024))
        output = {"result": request(value, mark_sent), "sent": sent}
    except Exception as exc:
        message = str(exc)[:300] if isinstance(exc, ValueError) else "Falha de DNS/TLS/rede."
        output = {"error": message, "sent": sent}
    try:
        sys.stdout.write(json.dumps(output, ensure_ascii=True))
    finally:
        watchdog.cancel()


if __name__ == "__main__":
    main()
