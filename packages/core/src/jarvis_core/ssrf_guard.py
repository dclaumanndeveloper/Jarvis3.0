"""Guarda centralizada contra SSRF para todas as saídas HTTP/HTTPS do core (Fase 17.4).

- Exige HTTPS na porta padrão (443), sem credenciais na URL, sem fragmentos e sem literais IP
  (incluindo formatos numéricos decimais, octais, hexadecimais e formas curtas).
- Bloqueia endereços de loopback, RFC1918, CGNAT (100.64.0.0/10), link-local/metadata de nuvem
  (169.254.169.254, fd00:ec2::254, fe80::/10), multicast, reservados e túneis IPv6 (NAT64,
  IPv4-mapped, 6to4, Teredo, ULA).
- Valida todas as respostas DNS e fixa o IP validado na conexão TCP preservando o hostname para
  SNI/certificado TLS (mitigação de DNS rebinding), além de validar redirecionamentos por salto.
"""

from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import ssl
import urllib.request
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

MAX_URL_LENGTH = 2048
MAX_REDIRECT_HOPS = 5

_BLOCKED_EXACT_HOSTS = frozenset(
    {
        "localhost",
        "ip6-localhost",
        "ip6-loopback",
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
    }
)
_BLOCKED_HOST_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".home",
    ".lan",
    ".corp",
    ".arpa",
    ".test",
    ".invalid",
    ".localdomain",
)
_NUMERIC_OR_HEX_HOST_RE = re.compile(
    r"^(?:0x[0-9a-f]+|0[0-7]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|0[0-7]+|[0-9]+))*$",
    re.I,
)
_LABEL_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")

_CGNAT = ipaddress.ip_network("100.64.0.0/10")
_NAT64_WELL_KNOWN = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL = ipaddress.ip_network("64:ff9b:1::/48")
_IPV6_ULA = ipaddress.ip_network("fc00::/7")
_IPV6_GLOBAL = ipaddress.ip_network("2000::/3")


class SSRFError(ValueError):
    """Recusa segura quando URL, DNS, IP ou salto de redirecionamento viola a guarda SSRF."""


def validate_public_ip(value: str) -> bool:
    """Retorna True somente se ``value`` for IP público roteável sem túneis ou faixas locais."""
    if not isinstance(value, str) or not value or "%" in value:
        return False
    try:
        address = ipaddress.ip_address(value.strip())
    except ValueError:
        return False
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    if address.version == 4:
        if address in _CGNAT:
            return False
        return address.is_global and not address.is_multicast
    if (
        address not in _IPV6_GLOBAL
        or address in _IPV6_ULA
        or address in _NAT64_WELL_KNOWN
        or address in _NAT64_LOCAL
        or address.sixtofour is not None
        or address.teredo is not None
    ):
        return False
    return address.is_global and not address.is_multicast


def _looks_like_ipv4_obfuscation(host: str) -> bool:
    if _NUMERIC_OR_HEX_HOST_RE.fullmatch(host):
        return True
    try:
        socket.inet_aton(host)
    except OSError:
        return False
    return True


def validate_public_https_url(value: str) -> str:
    """Valida e canonicaliza uma URL HTTPS pública estrita na porta 443."""
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_URL_LENGTH:
        raise SSRFError("Use uma URL HTTPS pública de até 2.048 caracteres.")
    if re.search(r"[\x00-\x20\x7f\\]", value):
        raise SSRFError("URL contém caracteres não permitidos.")
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError:
        raise SSRFError("Porta ou endereço inválido na URL.") from None
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or "@" in parsed.netloc
        or port not in (None, 443)
        or parsed.fragment
    ):
        raise SSRFError("Somente HTTPS na porta 443, sem credenciais ou fragmento.")
    try:
        host = parsed.hostname.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise SSRFError("Nome de servidor inválido.") from None
    if (
        len(host) > 253
        or "." not in host
        or host.endswith(".")
        or host in _BLOCKED_EXACT_HOSTS
        or host.endswith(_BLOCKED_HOST_SUFFIXES)
        or _looks_like_ipv4_obfuscation(host)
        or any(not _LABEL_RE.fullmatch(part) for part in host.split("."))
    ):
        raise SSRFError("Use um nome DNS público; endereços IP e redes locais são bloqueados.")
    canonical = urlunsplit(
        (
            "https",
            host,
            quote(parsed.path or "/", safe="/%:@!$&'()*+,;=-._~"),
            quote(parsed.query, safe="=&?/%:@!$'()*+,;~-._"),
            "",
        )
    )
    if len(canonical) > MAX_URL_LENGTH:
        raise SSRFError("URL codificada excede 2.048 caracteres.")
    return canonical


def resolve_public_addresses(
    hostname: str,
    port: int = 443,
    *,
    resolver=socket.getaddrinfo,
) -> tuple[str, ...]:
    """Resolve ``hostname`` via DNS e exige que todos os endereços retornados sejam públicos."""
    try:
        answers = resolver(hostname, port, type=socket.SOCK_STREAM)
    except OSError:
        raise SSRFError("Não foi possível resolver o nome DNS do destino.") from None
    addresses = tuple(dict.fromkeys(str(item[4][0]) for item in answers))
    if not addresses or any(not validate_public_ip(item) for item in addresses):
        raise SSRFError("Destino DNS não público; acesso bloqueado.")
    return addresses


def validate_redirect_target(
    current_url: str,
    location: str,
    *,
    same_host_only: bool = False,
) -> str:
    """Resolve um redirecionamento HTTP contra a guarda SSRF antes de seguir o salto."""
    if not isinstance(location, str) or not location.strip():
        raise SSRFError("Redirecionamento sem destino válido.")
    if re.search(r"[\x00-\x1f\x7f\\]", location):
        raise SSRFError("Destino de redirecionamento contém caracteres inválidos.")
    joined = urljoin(current_url, location.strip())
    if "#" in joined:
        raise SSRFError("Redirecionamento com fragmento não permitido.")
    target = validate_public_https_url(joined)
    if same_host_only and urlsplit(target).hostname != urlsplit(current_url).hostname:
        raise SSRFError(
            f"O site quis levar para outro site ({urlsplit(target).hostname})."
        )
    return target


def create_pinned_https_connection(
    hostname: str,
    addresses: tuple[str, ...],
    *,
    port: int = 443,
    timeout: float = 5.0,
    read_timeout: float | None = None,
    connect=socket.create_connection,
    https_connection_cls=http.client.HTTPSConnection,
) -> http.client.HTTPSConnection:
    """Abre ``HTTPSConnection`` conectando ao IP já validado (SNI permanece ``hostname``)."""
    if not addresses or any(not validate_public_ip(item) for item in addresses):
        raise SSRFError("Nenhum endereço público validado para conexão.")
    pinned_ip = addresses[0]
    connection = https_connection_cls(
        hostname,
        timeout=timeout,
        context=ssl.create_default_context(),
    )

    def _pinned_connect(_address, conn_timeout=timeout, source_address=None):
        sock = connect((pinned_ip, port), conn_timeout, source_address)
        if read_timeout is not None and hasattr(sock, "settimeout"):
            sock.settimeout(read_timeout)
        return sock

    connection._create_connection = _pinned_connect
    return connection


class PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    """Handler ``urllib`` que valida hostname + DNS e fixa a conexão no IP público validado."""

    def __init__(self, *, resolver=socket.getaddrinfo) -> None:
        super().__init__(context=ssl.create_default_context())
        self._resolver = resolver

    def https_open(self, req: urllib.request.Request):
        url = validate_public_https_url(req.full_url)
        host = urlsplit(url).hostname or ""
        addresses = resolve_public_addresses(host, 443, resolver=self._resolver)
        pinned_ip = addresses[0]

        class _PinnedConnection(http.client.HTTPSConnection):
            def _create_connection(self_conn, _addr, timeout=socket._GLOBAL_DEFAULT_TIMEOUT,
                                   source_address=None):
                return socket.create_connection((pinned_ip, 443), timeout, source_address)

        return self.do_open(_PinnedConnection, req)


def build_pinned_https_opener(*, resolver=socket.getaddrinfo) -> urllib.request.OpenerDirector:
    """Constroi um ``OpenerDirector`` sem proxy, sem redirects automáticos e com pinning SSRF."""

    class _RejectRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            raise SSRFError("Redirecionamento automático bloqueado pela guarda SSRF.")

    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _RejectRedirect(),
        PinnedHTTPSHandler(resolver=resolver),
    )
