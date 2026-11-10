"""Text-only public HTTPS retrieval; no ambient proxy, cookies or redirects.

Run through web_fetch_worker so DNS, connect and slow bodies have a hard deadline.
"""

import http.client
import ipaddress
import json
import re
import socket
import ssl
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

MAX_BYTES = 512 * 1024
TEXT_EXTRACTION_VERSION = 1


def public_address(value):
    if "%" in value:
        return False
    address = ipaddress.ip_address(value)
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    if address.version == 6 and (
        address not in ipaddress.ip_network("2000::/3")
        or address.sixtofour is not None
        or address.teredo is not None
    ):
        return False  # No NAT64/transition routes to embedded private IPv4.
    return address.is_global and not address.is_multicast


def public_url(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 2048:
        raise ValueError("Use uma URL HTTPS pública de até 2.048 caracteres.")
    if re.search(r"[\x00-\x20\x7f\\]", value):
        raise ValueError("URL contém caracteres não permitidos.")
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in (None, 443)
        or parsed.fragment
    ):
        raise ValueError("Somente HTTPS na porta 443, sem credenciais ou fragmento.")
    host = parsed.hostname.encode("idna").decode("ascii").lower()
    if (
        len(host) > 253
        or "." not in host
        or host.endswith(".")
        or any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", p) for p in host.split(".")
        )
        or host.endswith((".localhost", ".local", ".internal", ".home", ".test", ".invalid"))
        or re.fullmatch(r"[0-9.]+", host)
    ):
        raise ValueError("Use um nome DNS público; endereços IP e redes locais são bloqueados.")
    canonical = urlunsplit(
        (
            "https",
            host,
            quote(parsed.path or "/", safe="/%:@!$&'()*+,;=-._~"),
            quote(parsed.query, safe="=&?/%:@!$'()*+,;~-._"),
            "",
        )
    )
    if len(canonical) > 2048:
        raise ValueError("URL codificada excede 2.048 caracteres.")
    return canonical


class TextPage(HTMLParser):
    """Extract visible text, not code/links/media; never render remote HTML."""

    excluded = {"script", "style", "noscript", "iframe", "svg", "template", "form", "nav"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.parts, self.title_parts = [], [], []
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        # Void elements must not accidentally hide the rest of the document.
        if tag in {
            "area",
            "base",
            "br",
            "col",
            "embed",
            "hr",
            "img",
            "input",
            "link",
            "meta",
            "param",
            "source",
            "track",
            "wbr",
        }:
            if tag in {"br", "hr"} and not self.stack:
                self.parts.append("\n")
            return
        if self.stack or tag in self.excluded or any(k == "hidden" for k, _ in attrs):
            self.stack.append(tag)
        if tag == "title":
            self.in_title = True
        if tag in {"p", "div", "article", "section", "h1", "h2", "h3", "li"} and not self.stack:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.stack:
            if tag in self.stack:
                self.stack = self.stack[: len(self.stack) - 1 - self.stack[::-1].index(tag)]
            return
        if tag == "title":
            self.in_title = False
        if tag in {"p", "div", "article", "section", "h1", "h2", "h3", "li"}:
            self.parts.append("\n")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_data(self, data):
        if not self.stack:
            (self.title_parts if self.in_title else self.parts).append(data)


def clean_text(value, limit):
    if not isinstance(value, str):
        raise ValueError("Texto de fonte inválido.")
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", value)).strip()[:limit]


def html_text(value):
    parser = TextPage()
    parser.feed(value)
    return clean_text(" ".join(parser.title_parts), 300), clean_text(" ".join(parser.parts), 12001)


def fetch(url, expected, mark_sent):
    url = public_url(url)
    parsed = urlsplit(url)
    # Resolve once, reject mixed private/public answers, pin the checked IP.
    answers = socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)
    addresses = list(dict.fromkeys(item[4][0] for item in answers))
    if not addresses or any(not public_address(item) for item in addresses):
        raise ValueError("Destino DNS não público; acesso bloqueado.")
    connection = http.client.HTTPSConnection(
        parsed.hostname, timeout=5, context=ssl.create_default_context()
    )
    connection._create_connection = (
        lambda _address, timeout, source_address=None: socket.create_connection(
            (addresses[0], 443), timeout, source_address
        )
    )
    try:
        mark_sent()
        connection.request(
            "GET",
            urlunsplit(("", "", parsed.path, parsed.query, "")),
            headers={
                "User-Agent": "Jarvis3-Research/1.0",
                "Accept": expected,
                "Accept-Encoding": "identity",
                "Connection": "close",
            },
        )
        response = connection.getresponse()
        if 300 <= response.status < 400:
            raise ValueError("Redirecionamento bloqueado. Revise manualmente a URL final.")
        if response.status != 200:
            raise ValueError(
                f"HTTP {response.status}; sem repetição automática. "
                "SearXNG exige JSON habilitado (403 pode indicar formato desativado)."
            )
        if response.getheader("Content-Encoding", "identity").lower() != "identity":
            raise ValueError("Conteúdo comprimido não suportado; nenhum arquivo baixado.")
        content_type = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
        allowed = (
            {"application/json"} if expected == "application/json" else {"text/html", "text/plain"}
        )
        if content_type not in allowed:
            raise ValueError("A fonte não retornou texto/HTML ou JSON de pesquisa suportado.")
        body = response.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise ValueError("Resposta excede 512 KiB; conteúdo descartado.")
        return body.decode("utf-8", errors="replace"), content_type
    finally:
        connection.close()


def retrieve(request, mark_sent):
    kind, value = request["kind"], request["value"]
    now = datetime.now(timezone.utc).isoformat()
    if kind == "search":
        endpoint = public_url(request["endpoint"])
        if urlsplit(endpoint).query:
            raise ValueError("Endpoint de busca não pode conter query fixa.")
        query = urlencode(
            {
                "q": value,
                "format": "json",
                "categories": "general",
                "safesearch": 1,
                "language": "pt-BR",
            }
        )
        raw, _ = fetch(endpoint + "?" + query, "application/json", mark_sent)
        payload = json.loads(raw)
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            raise ValueError("Resposta SearXNG inválida.")
        sources, seen = [], set()
        for item in payload["results"][:100]:
            if not isinstance(item, dict):
                continue
            try:
                url = public_url(item.get("url"))
                title, snippet = html_text(str(item.get("content", ""))[:5000])
                title = clean_text(item.get("title", url), 300)
            except (ValueError, UnicodeError):
                continue
            if url in seen:
                continue
            seen.add(url)
            sources.append(
                {
                    "url": url,
                    "title": title,
                    "excerpt": snippet[:1000],
                    "text": "",
                    "truncated": False,
                    "retrieved_at": now,
                }
            )
            if len(sources) == 5:
                break
        return {
            "kind": kind,
            "sources": sources,
            "notice": "Trechos do buscador; páginas ainda não lidas. Sem verificação independente.",
        }
    if kind != "read":
        raise ValueError("Operação não permitida.")
    url = public_url(value)
    raw, content_type = fetch(url, "text/html, text/plain", mark_sent)
    title, text = html_text(raw) if content_type == "text/html" else (url, clean_text(raw, 12001))
    if not text:
        raise ValueError("Página sem texto extraível. JavaScript/login não são executados.")
    return {
        "kind": kind,
        "sources": [
            {
                "url": url,
                "title": title or url,
                "excerpt": text[:1200],
                "text": text[:12000],
                "truncated": len(text) > 12000,
                "retrieved_at": now,
            }
        ],
        "notice": (
            "Extrato do início do texto, não síntese por IA nem comprovação de fatos. "
            "Layout/CSS e conteúdo dinâmico podem limitar a extração."
        ),
    }
