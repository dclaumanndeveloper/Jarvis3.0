"""One bounded layer request per subprocess. URLs come from a fixed table, never from the request."""

import base64
import http.client
import json
import os
import socket
import ssl
import sys
import zlib
from threading import Timer

from .geo_image import SG_HOST, image_info, image_target
from .geo import REGIONAL, SOURCES, number, parse_contacts, path_for
from .web_fetch import public_address

MAX_BYTES = 8 * 1024 * 1024
# These providers answer 406 or compress anyway unless gzip is accepted; only they may send it.
DIGITRAFFIC_HOSTS = frozenset({"meri.digitraffic.fi", "tie.digitraffic.fi"})
GZIP_HOSTS = DIGITRAFFIC_HOSTS | {"api.tfl.gov.uk"}
TIMEOUT = 15
TYPES = {"application/json", "application/geo+json"}
IMAGE_TYPES = {"image/jpeg", "image/png"}


def fetch_json(host, path, *, connect=None, resolve=socket.getaddrinfo):
    """HTTPS GET of JSON from a host in SOURCES."""
    if host not in {source["host"] for source in SOURCES.values()}:
        raise ValueError("Destino não permitido.")
    body = _get(
        host, path, "application/json", TYPES, MAX_BYTES, "A fonte não retornou JSON.", connect, resolve,
        gzip=host in GZIP_HOSTS,
    )
    try:
        return json.loads(body)
    except (ValueError, RecursionError):
        raise ValueError("A resposta não é JSON válido.") from None


def fetch_image(camera_id, *, connect=None, resolve=socket.getaddrinfo):
    """One still image from the fixed camera host, at a path derived from a validated id."""
    from .geo_image import MAX_IMAGE_BYTES

    host, path = image_target(camera_id)
    # Singapore serves its JPEGs as octet-stream; the bytes are still checked by image_info below.
    types = IMAGE_TYPES | {"application/octet-stream"} if host == SG_HOST else IMAGE_TYPES
    body = _get(
        host, path, "image/jpeg, image/png", types, MAX_IMAGE_BYTES,
        "A fonte não retornou uma imagem.", connect, resolve,
    )
    image_info(body)
    return body


def _gunzip(body, limit):
    """A complete gzip stream that expands to at most ``limit`` bytes, or ValueError."""
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        data = inflater.decompress(body, limit + 1)
    except zlib.error:
        raise ValueError("Conteúdo comprimido inválido.") from None
    if len(data) > limit or inflater.unconsumed_tail:
        raise ValueError(f"Resposta excede {limit // (1024 * 1024)} MiB; descartada.")
    if not inflater.eof or inflater.unused_data:
        raise ValueError("Conteúdo comprimido inválido.")
    return data


def _get(host, path, accept, types, limit, type_message, connect, resolve, *, gzip=False):
    """HTTPS GET: public DNS answers only, pinned IP, no redirects, bounded body.

    Compression is refused, except gzip from the hosts that require it, with a bounded decompression."""
    if not path.startswith("/"):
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
            headers={"User-Agent": "Jarvis3-EarthPanel/1.0", "Accept": accept, "Accept-Encoding": "gzip" if gzip else "identity", "Connection": "close", **({"Digitraffic-User": "Jarvis3-EarthPanel"} if host in DIGITRAFFIC_HOSTS else {})},
        )
        response = connection.getresponse()
        if 300 <= response.status < 400:
            raise ValueError("Redirecionamento bloqueado.")
        if response.status != 200:
            raise ValueError(f"A fonte respondeu HTTP {response.status}.")
        encoding = response.getheader("Content-Encoding", "identity").lower()
        if encoding not in ({"identity", "gzip"} if gzip else {"identity"}):
            raise ValueError("Conteúdo comprimido não suportado.")
        if response.getheader("Content-Type", "").split(";", 1)[0].strip().lower() not in types:
            raise ValueError(type_message)
        body = response.read(limit + 1)
        if len(body) > limit:
            raise ValueError(f"Resposta excede {limit // (1024 * 1024)} MiB; descartada.")
        return _gunzip(body, limit) if encoding == "gzip" else body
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
        if "image" in request:
            output = {"image_base64": base64.b64encode(fetch_image(request["image"])).decode("ascii")}
        else:
            output = {"contacts": fetch_layer(request)}
    except Exception as exc:  # only deliberate validation messages leave the worker
        output = {"error": str(exc)[:200] if isinstance(exc, ValueError) else "Falha de DNS, TLS ou rede."}
    try:
        sys.stdout.write(json.dumps(output, ensure_ascii=True))
    finally:
        watchdog.cancel()


if __name__ == "__main__":
    main()
