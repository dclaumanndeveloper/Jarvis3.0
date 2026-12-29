"""Sincronização periódica opt-in de Outlook, feeds, Oura e Strava.

Somente leitura. Tokens ficam no cofre. Um conector por ciclo. Intervalo longo.
Falha não é repetida na hora.
"""

from __future__ import annotations

import json
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from .connector_live import LiveVault
from .feeds_connector import parse_rss_or_atom, sync_feeds, validate_feed_url
from .gmail_draft import _NoRedirect
from .health_connectors import sync_oura_metrics, sync_strava_activities
from .outlook_mail_connector import sync_outlook_delta
from .ssrf_guard import validate_public_https_url

STATE_FILE = "connector-periodic.json"
MIN_INTERVAL, MAX_INTERVAL = 15, 1440
DEFAULT_INTERVAL = 60
KINDS = ("outlook_mail", "feeds", "oura", "strava")
MAX_RESPONSE = 512 * 1024
GRAPH_DELTA = "https://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages/delta"
OURA_SLEEP = "https://api.ouraring.com/v2/usercollection/sleep"
STRAVA_ACT = "https://www.strava.com/api/v3/athlete/activities"


class ConnectorPeriodicError(ValueError):
    """Erro de configuração ou sincronização periódica extra."""


def _https(method: str, url: str, *, token: str = "", timeout: float = 20) -> tuple[int, object]:
    validate_public_https_url(url.split("?", 1)[0] if "graph.microsoft.com" not in url else url)
    request = Request(url, method=method)
    request.add_header("Accept", "application/json, application/xml, text/xml, */*")
    if token:
        request.add_header("Authorization", "Bearer " + token)
    opener = build_opener(_NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE + 1)
            status = getattr(response, "status", 200)
    except HTTPError as error:
        raw = error.read(MAX_RESPONSE + 1)
        status = error.code
    except (URLError, TimeoutError, OSError) as exc:
        raise ConnectorPeriodicError("Sem resposta do provedor.") from exc
    if len(raw) > MAX_RESPONSE:
        raise ConnectorPeriodicError("Resposta do provedor excedeu o limite.")
    text = raw.decode("utf-8", "replace")
    if "json" in ("" if not token else "json") or text[:1] in "{[":
        try:
            return status, json.loads(text)
        except ValueError:
            return status, text
    return status, text


class ConnectorPeriodicService:
    def __init__(self, workspace, engine, *, vaults=None, http=_https, clock=time.time):
        self.workspace = workspace
        self.engine = engine
        self._http = http
        self._clock = clock
        self._lock = threading.RLock()
        self._vaults = vaults or {kind: LiveVault(workspace, kind) for kind in KINDS}
        self._path = workspace / STATE_FILE
        self._state = self._load()

    def _default(self):
        return {
            "periodic": False,
            "interval_minutes": DEFAULT_INTERVAL,
            "last_sync": {},
            "feed_urls": [],
        }

    def _load(self):
        state = self._default()
        if not self._path.exists() or self._path.is_symlink():
            return state
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return state
        if isinstance(raw, dict):
            state.update({k: raw[k] for k in state if k in raw})
        return state

    def _save(self):
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._state, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self._path)

    def status(self):
        with self._lock:
            connected = {
                kind: (
                    bool(self._state.get("feed_urls"))
                    if kind == "feeds"
                    else self._vaults[kind].load_secret() is not None
                )
                for kind in KINDS
            }
            return {
                "connected": connected,
                "periodic": bool(self._state.get("periodic")),
                "interval_minutes": int(self._state.get("interval_minutes") or DEFAULT_INTERVAL),
                "last_sync": dict(self._state.get("last_sync") or {}),
                "feed_urls": list(self._state.get("feed_urls") or []),
                "read_only": True,
            }

    def configure(self, payload: dict):
        if not isinstance(payload, dict):
            raise ConnectorPeriodicError("Configuração inválida.")
        interval = payload.get("interval_minutes", self._state.get("interval_minutes"))
        if type(interval) is not int or not MIN_INTERVAL <= interval <= MAX_INTERVAL:
            raise ConnectorPeriodicError("Intervalo de 15 a 1440 minutos.")
        urls = payload.get("feed_urls", self._state.get("feed_urls") or [])
        if not isinstance(urls, list):
            raise ConnectorPeriodicError("Lista de feeds inválida.")
        clean = []
        for item in urls[:10]:
            if isinstance(item, str) and item.strip():
                clean.append(validate_feed_url(item.strip()))
        with self._lock:
            self._state["interval_minutes"] = interval
            self._state["feed_urls"] = clean
            if "periodic" in payload:
                if type(payload["periodic"]) is not bool:
                    raise ConnectorPeriodicError("Sinalizador periódico inválido.")
                self._state["periodic"] = payload["periodic"]
            self._save()
        return self.status()

    def connect_token(self, kind: str, token: str):
        if kind not in {"outlook_mail", "oura", "strava"}:
            raise ConnectorPeriodicError("Conector inválido.")
        if not isinstance(token, str) or not 16 <= len(token.strip()) <= 4000:
            raise ConnectorPeriodicError("Token inválido.")
        self._vaults[kind].save_secret({"token": token.strip()})
        return self.status()

    def disconnect(self, kind: str):
        if kind not in KINDS:
            raise ConnectorPeriodicError("Conector inválido.")
        if kind != "feeds":
            try:
                self._vaults[kind].forget_secret()
            except Exception:
                pass
        return self.status()

    def _token(self, kind: str) -> str:
        secret = self._vaults[kind].load_secret()
        token = secret.get("token") if isinstance(secret, dict) else None
        if not isinstance(token, str) or len(token) < 16:
            raise ConnectorPeriodicError("Conecte este conector antes de sincronizar.")
        return token

    def _connector_id(self, kind: str) -> str:
        labels = {
            "outlook_mail": "Outlook leitura",
            "feeds": "Feeds leitura",
            "oura": "Oura leitura",
            "strava": "Strava leitura",
        }
        return self.engine.ensure_registered(kind, labels[kind])["id"]

    def sync(self, kind: str) -> dict:
        if kind not in KINDS:
            raise ConnectorPeriodicError("Conector inválido.")
        if kind == "outlook_mail":
            stats = self._sync_outlook()
        elif kind == "feeds":
            stats = self._sync_feeds()
        elif kind == "oura":
            stats = self._sync_oura()
        else:
            stats = self._sync_strava()
        with self._lock:
            last = dict(self._state.get("last_sync") or {})
            last[kind] = float(self._clock())
            self._state["last_sync"] = last
            self._save()
        return stats

    def _sync_outlook(self) -> dict:
        token = self._token("outlook_mail")
        cid = self._connector_id("outlook_mail")

        def fetch(cursor: str) -> dict:
            url = cursor or (GRAPH_DELTA + "?" + urlencode({"$top": "10"}))
            status, payload = self._http("GET", url, token=token)
            if status != 200 or not isinstance(payload, dict):
                raise ConnectorPeriodicError("Delta do Outlook inválido.")
            return payload

        return sync_outlook_delta(self.engine, cid, fetch, max_pages=3)

    def _sync_feeds(self) -> dict:
        urls = list(self._state.get("feed_urls") or [])
        if not urls:
            raise ConnectorPeriodicError("Informe ao menos um feed HTTPS.")
        cid = self._connector_id("feeds")
        index = {"i": 0}

        def fetch_page(cursor: str) -> dict:
            if index["i"] >= len(urls):
                return {"items": [], "next_cursor": cursor, "has_more": False}
            url = urls[index["i"]]
            status, payload = self._http("GET", url, token="")
            if status != 200 or not isinstance(payload, str):
                raise ConnectorPeriodicError("Feed inválido.")
            items = parse_rss_or_atom(payload, source_name=url[:80])
            index["i"] += 1
            return {
                "items": items,
                "next_cursor": str(index["i"]),
                "has_more": index["i"] < len(urls),
            }

        return sync_feeds(self.engine, cid, fetch_page, max_pages=5)

    def _sync_oura(self) -> dict:
        token = self._token("oura")
        cid = self._connector_id("oura")

        def fetch(cursor: str) -> dict:
            url = OURA_SLEEP + (("?" + urlencode({"next_token": cursor})) if cursor else "")
            status, payload = self._http("GET", url, token=token)
            if status != 200 or not isinstance(payload, dict):
                raise ConnectorPeriodicError("Resposta Oura inválida.")
            return payload

        return sync_oura_metrics(self.engine, cid, fetch, max_pages=3)

    def _sync_strava(self) -> dict:
        token = self._token("strava")
        cid = self._connector_id("strava")

        def fetch(cursor: str) -> dict:
            page = int(cursor) if cursor.isdigit() else 1
            url = STRAVA_ACT + "?" + urlencode({"page": str(page), "per_page": "10"})
            status, payload = self._http("GET", url, token=token)
            if status != 200 or not isinstance(payload, list):
                raise ConnectorPeriodicError("Resposta Strava inválida.")
            nxt = str(page + 1) if len(payload) >= 10 else ""
            return {"activities": payload, "next_cursor": nxt}

        return sync_strava_activities(self.engine, cid, fetch, max_pages=3)

    def tick(self):
        with self._lock:
            if not self._state.get("periodic"):
                return None
            interval = int(self._state.get("interval_minutes") or DEFAULT_INTERVAL) * 60
            last = dict(self._state.get("last_sync") or {})
        now = float(self._clock())
        for kind in KINDS:
            if kind == "feeds":
                if not self._state.get("feed_urls"):
                    continue
            elif self._vaults[kind].load_secret() is None:
                continue
            previous = float(last.get(kind) or 0)
            if now - previous < interval:
                continue
            try:
                return {"kind": kind, "stats": self.sync(kind)}
            except (ConnectorPeriodicError, ValueError):
                with self._lock:
                    stamp = dict(self._state.get("last_sync") or {})
                    stamp[kind] = now
                    self._state["last_sync"] = stamp
                    self._save()
                return {"kind": kind, "error": True}
        return None
