"""Conectores de clima, RSS/Atom e Hacker News para briefings somente leitura (Fase 20.5).

- Valida URLs de feeds e APIs via ``ssrf_guard.validate_public_https_url``.
- Analisa feeds RSS 2.0 e Atom com ``xml.etree.ElementTree``, remove HTML/scripts, mascara
  segredos via ``secret_scanner``, sinaliza ``prompt_injection`` e marca ``untrusted_content``.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

from .connector_sync import ConnectorSyncEngine, ConnectorSyncError
from .gmail_connector import _strip_html
from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets
from .ssrf_guard import SSRFError, validate_public_https_url

MAX_XML_BYTES = 2 * 1024 * 1024


class FeedsConnectorError(ValueError):
    """Erro de validação, parsing ou sincronização de clima/feeds."""


def validate_feed_url(url: str) -> str:
    """Exige URL HTTPS pública sem IPs privados ou metadata."""
    try:
        return validate_public_https_url(url)
    except SSRFError as exc:
        raise FeedsConnectorError(str(exc)) from exc


def parse_rss_or_atom(xml_text: str, *, source_name: str = "rss") -> list[dict]:
    """Analisa XML RSS 2.0 ou Atom devolvendo itens sanitizados e marcados não confiáveis."""
    if not isinstance(xml_text, str) or not xml_text.strip():
        raise FeedsConnectorError("Conteúdo XML do feed vazio.")
    if len(xml_text.encode("utf-8")) > MAX_XML_BYTES:
        raise FeedsConnectorError("Feed XML excede 2 MiB.")
    if "<!DOCTYPE" in xml_text.upper() or "<!ENTITY" in xml_text.upper():
        raise FeedsConnectorError("Declarações DTD/ENTITY não são permitidas em feeds XML.")
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise FeedsConnectorError("Feed XML inválido.") from exc

    def _local_tag(elem) -> str:
        return elem.tag.rsplit("}", 1)[-1].lower()

    entries = []
    if _local_tag(root) == "rss":
        channel = root.find("channel")
        nodes = channel.findall("item") if channel is not None else root.findall(".//item")
        for idx, node in enumerate(nodes[:50]):
            title = (node.findtext("title") or "").strip()
            link = (node.findtext("link") or "").strip()
            desc = _strip_html(node.findtext("description") or "")
            guid = (node.findtext("guid") or link or f"{source_name}#{idx}").strip()
            pub = (node.findtext("pubDate") or "").strip()
            entries.append((guid, title, desc, link, pub))
    else:
        nodes = [el for el in root if _local_tag(el) == "entry"]
        for idx, node in enumerate(nodes[:50]):
            title = ""
            summary = ""
            link = ""
            entry_id = ""
            updated = ""
            for child in node:
                tag = _local_tag(child)
                if tag == "title":
                    title = (child.text or "").strip()
                elif tag in {"summary", "content"}:
                    summary = _strip_html(child.text or "")
                elif tag == "link":
                    link = (child.attrib.get("href") or child.text or "").strip()
                elif tag == "id":
                    entry_id = (child.text or "").strip()
                elif tag == "updated":
                    updated = (child.text or "").strip()
            eid_val = entry_id or link or f"{source_name}#{idx}"
            entries.append((eid_val, title, summary, link, updated))

    out: list[dict] = []
    for eid, title, body, link, ts in entries:
        masked_title, _ = mask_secrets(title[:300], include_pii=False)
        masked_body, _ = mask_secrets(body, include_pii=False)
        inj = inspect_untrusted_text(f"{masked_title}\n{masked_body}", source="rss_feed")
        safe_link = ""
        if link:
            try:
                safe_link = validate_feed_url(link)
            except FeedsConnectorError:
                safe_link = ""
        out.append(
            {
                "external_id": eid[:160],
                "title": masked_title or eid[:160],
                "body_text": masked_body,
                "author": source_name[:120],
                "source_url": safe_link[:500],
                "item_timestamp": ts[:64],
                "injection_suspicious": bool(inj["suspicious"]),
                "untrusted_content": True,
            }
        )
    return out


def normalize_weather_snapshot(payload: dict) -> dict:
    """Normaliza leitura de clima (somente leitura) com marcação ``untrusted_content``."""
    if not isinstance(payload, dict):
        raise FeedsConnectorError("Snapshot de clima inválido.")
    loc = str(payload.get("location") or "").strip()[:120]
    if not loc:
        raise FeedsConnectorError("Informe location no snapshot de clima.")
    temp = payload.get("temperature_c")
    if isinstance(temp, bool) or not isinstance(temp, (int, float)):
        raise FeedsConnectorError("temperature_c numérico obrigatório.")
    cond = str(payload.get("condition") or "")[:120]
    precip = payload.get("precipitation_pct", 0)
    body = f"{loc}: {temp}°C, {cond}, chuva {precip}%"
    masked, _ = mask_secrets(body, include_pii=False)
    inj = inspect_untrusted_text(masked, source="weather_feed")
    return {
        "external_id": f"weather:{loc.casefold()}"[:160],
        "title": f"Clima — {loc}",
        "body_text": masked,
        "author": "weather",
        "item_timestamp": str(payload.get("observed_at") or "")[:64],
        "injection_suspicious": bool(inj["suspicious"]),
        "untrusted_content": True,
    }


def normalize_hn_items(items: list[dict]) -> list[dict]:
    """Normaliza histórias do Hacker News aplicando guarda SSRF e detector de injection."""
    if not isinstance(items, list):
        raise FeedsConnectorError("Lista Hacker News inválida.")
    out = []
    for entry in items[:50]:
        if not isinstance(entry, dict):
            continue
        eid = f"hn:{entry.get('id', '')}".strip()[:160]
        title = str(entry.get("title") or "")[:300]
        if not eid or eid == "hn:" or not title:
            continue
        score = int(entry.get("score") or 0)
        by = str(entry.get("by") or "hn")[:80]
        raw_url = str(entry.get("url") or "").strip()
        safe_url = ""
        if raw_url:
            try:
                safe_url = validate_feed_url(raw_url)
            except FeedsConnectorError:
                safe_url = ""
        body = f"Pontos: {score} | Autor: {by} | URL: {safe_url or '(discussão HN)'}"
        masked_title, _ = mask_secrets(title, include_pii=False)
        inj = inspect_untrusted_text(f"{masked_title}\n{body}", source="hn_feed")
        out.append(
            {
                "external_id": eid,
                "title": masked_title,
                "body_text": body,
                "author": by,
                "source_url": safe_url[:500],
                "injection_suspicious": bool(inj["suspicious"]),
                "untrusted_content": True,
            }
        )
    return out


def sync_feeds(
    engine: ConnectorSyncEngine,
    connector_id: str,
    fetch_page,
    *,
    max_pages: int = 10,
) -> dict:
    """Sincroniza clima, RSS/Atom ou Hacker News no conector ``feeds``."""
    conn_row = engine.get_connector(connector_id)
    if conn_row is None or conn_row["kind"] != "feeds":
        raise FeedsConnectorError("Conector feeds não encontrado.")
    try:
        return {
            **engine.sync_pages(connector_id, fetch_page, max_pages=max_pages),
            "read_only": True,
        }
    except ConnectorSyncError as exc:
        raise FeedsConnectorError(str(exc)) from exc


def briefing_feed_digest(
    engine: ConnectorSyncEngine,
    *,
    connector_id: str | None = None,
    limit: int = 20,
) -> dict:
    """Retorna digest consolidado de clima/notícias/RSS para briefings locais."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise FeedsConnectorError("limit deve ficar entre 1 e 100.")
    status = engine.status()
    targets = [
        c["id"]
        for c in status["connectors"]
        if c["kind"] == "feeds" and (not connector_id or c["id"] == connector_id)
    ]
    entries = []
    injection_warnings = 0
    for cid in targets:
        for item in engine.list_items(cid, limit=limit):
            if item["injection_suspicious"]:
                injection_warnings += 1
            entries.append(item)
            if len(entries) >= limit:
                break
    return {
        "read_only": True,
        "total": len(entries[:limit]),
        "injection_warnings": injection_warnings,
        "items": entries[:limit],
        "untrusted_content": True,
    }
