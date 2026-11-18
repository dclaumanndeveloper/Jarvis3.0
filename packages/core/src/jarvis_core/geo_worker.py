"""One bounded layer request per subprocess. URLs come from a fixed table, never from the request."""

import http.client
import json
import os
import socket
import ssl
import sys
from threading import Timer

from .geo import REGIONAL, SOURCES, number, parse_contacts, path_for
from .web_fetch import public_address

MAX_BYTES = 4 * 1024 * 1024
TIMEOUT = 15
TYPES = {"application/json", "application/geo+json"}


def fetch_json(host, path, *, connect=None, resolve=socket.getaddrinfo):
    """HTTPS GET to a host from SOURCES: public DNS answers only, pinned IP, no redirects, bounded body."""
    if host not in {source["host"] for source in SOURCES.values()} or not path.startswith("/"):
        raise ValueError("Destino não permitido.")
    answers = resolve(host, 443, type=socket.SOCK_STREAM)
    addresses = list(dict.fromkeys(item[4][0] for item in answers))
    if not addresses or any(not public_address(item) for item in addresses):
        raise ValueError("Destino DNS não público; acesso bloqueado.")
    connection = connect(host) if connect else http.client.HTTPSConnection(
        host, timeout=TIMEOUT, context=ssl.create_default_context()
    )
    if not connect:
        connection._create_connection = lambda _address, timeout, source_address=None: socket.create_connection(
            (addresses[0], 443), timeout, source_address
        )
    try:
        connection.request(
            "GET", path,
            headers={"User-Agent": "Jarvis3-EarthPanel/1.0", "Accept": "application/json", "Accept-Encoding": "identity", "Connection": "close"},
        )
        response = connection.getresponse()
        if 300 <= response.status < 400:
            raise ValueError("Redirecionamento bloqueado.")
        if response.status != 200:
            raise ValueError(f"A fonte respondeu HTTP {response.status}.")
        if response.getheader("Content-Encoding", "identity").lower() != "identity":
            raise ValueError("Conteúdo comprimido não suportado.")
        if response.getheader("Content-Type", "").split(";", 1)[0].strip().lower() not in TYPES:
            raise ValueError("A fonte não retornou JSON.")
        body = response.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise ValueError("Resposta excede 4 MiB; descartada.")
        try:
            return json.loads(body)
        except (ValueError, RecursionError):
            raise ValueError("A resposta não é JSON válido.") from None
    finally:
        connection.close()


def fetch_layer(request, **kwargs):
    layer = request["layer"]
    if layer not in SOURCES:
        raise ValueError("Camada inválida.")
    latitude = longitude = 0.0
    if layer in REGIONAL:
        latitude, longitude = number(request["latitude"], -90, 90), number(request["longitude"], -180, 180)
    now = number(request["now"], 0, 4_102_444_800)
    source = SOURCES[layer]
    payload = fetch_json(source["host"], path_for(layer, latitude, longitude), **kwargs)
    extra = fetch_json(source["host"], source["extra_path"], **kwargs) if "extra_path" in source else None
    return parse_contacts(layer, payload, now, extra=extra, center=(latitude, longitude))


def main():
    watchdog = Timer(22, lambda: os._exit(124))
    watchdog.daemon = True
    watchdog.start()
    try:
        request = json.loads(sys.stdin.buffer.read(4097))
        output = {"contacts": fetch_layer(request)}
    except Exception as exc:  # only deliberate validation messages leave the worker
        output = {"error": str(exc)[:200] if isinstance(exc, ValueError) else "Falha de DNS, TLS ou rede."}
    try:
        sys.stdout.write(json.dumps(output, ensure_ascii=True))
    finally:
        watchdog.cancel()


if __name__ == "__main__":
    main()
