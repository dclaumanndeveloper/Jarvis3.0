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
import ipaddress
import re
import socket
import ssl
import time
from urllib.parse import unquote, urljoin, urlsplit

from .web_fetch import public_address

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
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_URL:
        raise DownloadError("Informe um endereço HTTPS de até 2.048 caracteres.")
    value = value.strip()
    if any(ord(c) <= 32 or ord(c) == 127 for c in value):
        raise DownloadError("O endereço não pode ter espaços nem caracteres de controle.")
    parts = urlsplit(value)
    try:
        port = parts.port
    except ValueError:
        raise DownloadError("Endereço inválido.") from None
    if parts.scheme != "https" or not parts.hostname:
        raise DownloadError("Só endereços https:// são aceitos.")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise DownloadError("O endereço não pode conter usuário nem senha.")
    if port not in (None, 443):
        raise DownloadError("Só a porta padrão do HTTPS (443) é aceita.")
    if parts.fragment:
        raise DownloadError("Remova o trecho depois de # do endereço.")
    host = parts.hostname.lower()
    if not HOST.fullmatch(host) or len(host) > 253:
        raise DownloadError("Nome de servidor inválido (use um nome, não um endereço IP).")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise DownloadError("Use o nome do servidor, não um endereço IP.")
    path = parts.path or "/"
    return host, path + ("?" + parts.query if parts.query else ""), path


def file_name(url):
    """The last path segment, decoded; the caller still validates it as a model name."""
    path = urlsplit(url.strip()).path
    return unquote(path.rsplit("/", 1)[-1]) if path else ""


def _connect(host, address):
    connection = http.client.HTTPSConnection(
        host, timeout=CONNECT_TIMEOUT, context=ssl.create_default_context()
    )
    connection._create_connection = lambda _address, timeout, source_address=None: (
        _pinned(address, timeout, source_address)
    )
    return connection


def _pinned(address, timeout, source_address):
    stream = socket.create_connection((address, 443), timeout, source_address)
    stream.settimeout(READ_TIMEOUT)
    return stream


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
            answers = resolve(host, 443, type=socket.SOCK_STREAM)
        except OSError:
            raise DownloadError("Não foi possível resolver o nome do servidor.") from None
        addresses = list(dict.fromkeys(item[4][0] for item in answers))
        if not addresses or any(not public_address(item) for item in addresses):
            raise DownloadError("O servidor aponta para um endereço não público; acesso bloqueado.")
        connection = connect(host) if connect else _connect(host, addresses[0])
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
                current = urljoin(current, location.strip())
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
