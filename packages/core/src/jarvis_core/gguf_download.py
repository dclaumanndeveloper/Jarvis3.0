"""One bounded HTTPS download for a GGUF file; it writes bytes through a callback only.

Rules, all enforced here and not by the caller:

- ``https`` only, default port only, no login in the address, no IP literals, no fragment.
- Every hop (the first address and each redirect) is resolved again and refused unless every
  answer is a public address; the connection is pinned to the checked address.
- At most ``MAX_REDIRECTS`` redirects, each to another ``https`` address that passes the same
  checks. Hugging Face, for example, answers with a same-host redirect and then a signed link on a
  CDN host.
- No cookies, credentials, referer or compression; ``GET`` only; the provider sees the IP and the
  time.
- The body is streamed in chunks, bounded by ``max_size`` and by a deadline, and stops when
  cancelled.
"""

from __future__ import annotations

import http.client
import re
import socket
import time
from urllib.parse import unquote, urlsplit

from .ssrf_guard import (
    SSRFError,
    create_pinned_https_connection,
    resolve_public_addresses,
    validate_public_https_url,
    validate_redirect_target,
)

MAX_URL = 2048
MAX_REDIRECTS = 5
CONNECT_TIMEOUT = 20
READ_TIMEOUT = 30
DEADLINE = 6 * 3600
CHUNK = 1 << 20
REDIRECTS = frozenset({301, 302, 303, 307, 308})
HOST = re.compile(
    r"[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+"
)


_BROKEN = "A conexão falhou ou foi interrompida durante o download."


class DownloadError(ValueError):
    """Safe, user-facing message."""


def parse_url(value):
    """(host, request target, path without query) for an acceptable address, or DownloadError."""
    if not isinstance(value, str):
        raise DownloadError("Informe um endereço HTTPS de até 2.048 caracteres.")
    try:
        canonical = validate_public_https_url(value.strip())
    except SSRFError as exc:
        raise DownloadError(str(exc)) from None
    parts = urlsplit(canonical)
    path = parts.path or "/"
    return parts.hostname, path + ("?" + parts.query if parts.query else ""), path


def file_name(url):
    """The last path segment, decoded; the caller still validates it as a model name."""
    path = urlsplit(url.strip()).path
    return unquote(path.rsplit("/", 1)[-1]) if path else ""


def _connect(host, addresses):
    return create_pinned_https_connection(
        host,
        addresses,
        timeout=CONNECT_TIMEOUT,
        read_timeout=READ_TIMEOUT,
    )


def download(
    url,
    write,
    *,
    cancel,
    max_size,
    on_start=None,
    connect=None,
    resolve=socket.getaddrinfo,
    clock=time.monotonic,
    deadline=DEADLINE,
    chunk=CHUNK,
):
    """Stream ``url`` to ``write(bytes)``. Returns ``{"size", "host", "hops"}`` or raises.

    ``on_start(total_or_None, host)`` runs after the headers and before the first byte is written;
    it may raise to refuse (for example when the disk is too small). ``cancel`` is a
    ``threading.Event``.
    """
    limit = clock() + deadline
    current, hops = url.strip(), 0
    while True:
        host, target, _ = parse_url(current)
        try:
            addresses = resolve_public_addresses(host, 443, resolver=resolve)
        except SSRFError as exc:
            raise DownloadError(str(exc)) from None
        connection = connect(host) if connect else _connect(host, addresses)
        try:
            try:
                connection.request(
                    "GET",
                    target,
                    headers={
                        "User-Agent": "Jarvis3-ModelDownload/1.0",
                        "Accept": "*/*",
                        "Accept-Encoding": "identity",
                        "Connection": "close",
                    },
                )
                response = connection.getresponse()
            except (OSError, http.client.HTTPException):
                raise DownloadError(_BROKEN) from None
            status = response.status
            if status in REDIRECTS:
                location = response.getheader("Location")
                if not location or hops >= MAX_REDIRECTS:
                    raise DownloadError(
                        "Redirecionamentos demais ou sem destino; download recusado."
                    )
                hops += 1
                try:
                    current = validate_redirect_target(current, location)
                except SSRFError as exc:
                    raise DownloadError(str(exc)) from None
                continue
            if status != 200:
                hint = (
                    " O arquivo pode exigir login ou aceite de termos;"
                    " o Jarvis não envia credenciais."
                    if status in (401, 403)
                    else ""
                )
                raise DownloadError(f"A fonte respondeu HTTP {status}.{hint}")
            if response.getheader("Content-Encoding", "identity").lower() != "identity":
                raise DownloadError("Conteúdo comprimido não suportado.")
            total = _length(response.getheader("Content-Length"))
            if total is not None and total > max_size:
                raise DownloadError("O arquivo anunciado passa do tamanho máximo aceito.")
            if on_start is not None:
                on_start(total, host)
            received = 0
            while True:
                if cancel.is_set():
                    raise InterruptedError()
                if clock() > limit:
                    raise DownloadError("O download passou do tempo máximo e foi interrompido.")
                try:
                    block = response.read(chunk)
                except (OSError, http.client.HTTPException):
                    raise DownloadError(_BROKEN) from None
                if not block:
                    break
                received += len(block)
                if received > max_size or (total is not None and received > total):
                    raise DownloadError("O servidor enviou mais bytes do que o permitido.")
                write(block)
            if total is not None and received != total:
                raise DownloadError("O download terminou antes do fim do arquivo.")
            return {"size": received, "host": host, "hops": hops}
        finally:
            connection.close()


def _length(value):
    if value is None:
        return None
    try:
        number = int(value)
    except ValueError:
        raise DownloadError("Tamanho anunciado inválido.") from None
    if number < 0:
        raise DownloadError("Tamanho anunciado inválido.")
    return number
