"""Sincronização ao vivo somente leitura: Gmail, Google Drive e Notion.

Credenciais ficam só no cofre do sistema. Nenhum Client ID acompanha o projeto.
A sincronização periódica é opt-in. Paginação e HTTP 429 são tratados sem
repetir escrita (estas chamadas são só leitura). Testes injetam HTTP e cofre.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from .calendar_auth import CalendarVault, OAuthCallback
from .gdrive_connector import GDRIVE_READONLY_SCOPE, sync_gdrive_authorized
from .gmail_connector import GMAIL_READONLY_SCOPE, parse_mime_email, sync_gmail_pages
from .gmail_draft import _NoRedirect
from .notion_connector import sync_notion_authorized
from .ssrf_guard import validate_public_https_url

TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GMAIL_LIST = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
GMAIL_GET = "https://gmail.googleapis.com/gmail/v1/users/me/messages/"
DRIVE_FILES = "https://www.googleapis.com/drive/v3/files"
NOTION_API = "https://api.notion.com/v1/"
CLIENT_ID = re.compile(r"[0-9A-Za-z._-]{6,150}\.apps\.googleusercontent\.com")
CLIENT_SECRET = re.compile(r"[0-9A-Za-z._~-]{0,200}")
NOTION_TOKEN = re.compile(r"[A-Za-z0-9_-]{20,200}")
ID_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")
MAX_RESPONSE = 512 * 1024
MIN_INTERVAL, MAX_INTERVAL = 15, 1440
DEFAULT_INTERVAL = 60
STATE_FILE = "connector-live.json"


class ConnectorLiveError(ValueError):
    """Erro de conexão, cota ou sincronização ao vivo."""


class RateLimited(ConnectorLiveError):
    def __init__(self, retry_after: float):
        super().__init__("Limite de taxa do provedor; a próxima tentativa espera.")
        self.retry_after = retry_after


class LiveVault(CalendarVault):
    def __init__(self, workspace, kind: str):
        super().__init__(workspace)
        digest = hashlib.sha256(str(workspace.resolve()).encode()).hexdigest()
        self.service = f"Jarvis3.Live.{kind}." + digest
        self._kind = kind

    def save_secret(self, payload: dict) -> None:
        backend = self.backend()
        raw = json.dumps(payload, ensure_ascii=False)
        if len(raw) > 16000:
            raise ConnectorLiveError("Segredo excede o limite do cofre.")
        backend.set_password(self.service, self._kind, raw)
        stored = backend.get_password(self.service, self._kind)
        if stored != raw:
            raise ConnectorLiveError("Gravação no cofre não confirmada.")

    def load_secret(self) -> dict | None:
        try:
            backend = self.backend()
        except ValueError:
            return None
        raw = backend.get_password(self.service, self._kind)
        if raw is None:
            return None
        try:
            value = json.loads(raw)
        except ValueError:
            return None
        return value if isinstance(value, dict) else None

    def forget_secret(self) -> None:
        try:
            backend = self.backend()
        except ValueError:
            return
        if backend.get_password(self.service, self._kind) is not None:
            backend.delete_password(self.service, self._kind)


def _https_json(method, url, *, token, body=None, extra_headers=None, opener=None):
    canonical = validate_public_https_url(url.split("?", 1)[0] if "?" in url else url)
    if not (
        canonical.startswith("https://gmail.googleapis.com/")
        or canonical.startswith("https://www.googleapis.com/drive/v3/")
        or canonical.startswith("https://api.notion.com/v1/")
        or canonical in {TOKEN_URL, REVOKE_URL}
    ):
        raise ConnectorLiveError("Destino de rede não permitido.")
    headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
    if extra_headers:
        headers.update(extra_headers)
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    request = Request(url, data=data, headers=headers, method=method)
    try:
        with (opener or build_opener(_NoRedirect())).open(request, timeout=20) as reply:
            raw = reply.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise ConnectorLiveError("Resposta excede o limite.")
            return reply.status, json.loads(raw) if raw else {}
    except HTTPError as error:
        retry = 0.0
        if error.code == 429:
            header = error.headers.get("Retry-After") if error.headers else None
            try:
                retry = min(max(float(header), 1.0), 3600.0) if header else 60.0
            except (TypeError, ValueError):
                retry = 60.0
            raise RateLimited(retry) from None
        if 400 <= error.code < 500:
            raise ConnectorLiveError("O provedor recusou a leitura.") from None
        raise ConnectorLiveError("Falha temporária ao ler o provedor.") from None
    except URLError:
        raise ConnectorLiveError("Sem rede para o provedor.") from None


def post_form(url, fields):
    if url not in {TOKEN_URL, REVOKE_URL}:
        raise ConnectorLiveError("Destino não permitido.")
    request = Request(
        url,
        data=urlencode(fields).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    try:
        with build_opener(_NoRedirect()).open(request, timeout=10) as reply:
            raw = reply.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise ConnectorLiveError("Resposta excede o limite.")
            return reply.status, json.loads(raw) if raw else {}
    except HTTPError as error:
        with error:
            return error.code, {}


class ConnectorLiveService:
    """Conexão, cofre, sync manual e sync periódico opt-in."""

    def __init__(
        self,
        workspace,
        engine,
        *,
        vaults=None,
        http=_https_json,
        token_http=post_form,
        oauth_factory=OAuthCallback,
        clock=time.time,
    ):
        self.workspace = workspace
        self.engine = engine
        self._http = http
        self._token_http = token_http
        self._oauth_factory = oauth_factory
        self._clock = clock
        self._lock = threading.RLock()
        self._vaults = vaults or {
            "gmail": LiveVault(workspace, "gmail"),
            "google_drive": LiveVault(workspace, "drive"),
            "notion": LiveVault(workspace, "notion"),
        }
        self._oauth = {}
        self._connecting = {}
        self._cancel = {}
        self._backoff_until = {}
        self._message = ""
        self._state_path = workspace / STATE_FILE
        self._state = self._load_state()

    def _load_state(self):
        default = {
            "periodic": False,
            "interval_minutes": DEFAULT_INTERVAL,
            "last_sync": {},
            "drive_folders": [],
            "notion_pages": [],
            "notion_databases": [],
        }
        if not self._state_path.exists() or self._state_path.is_symlink():
            return default
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default
        if not isinstance(raw, dict):
            return default
        default.update({k: raw[k] for k in default if k in raw})
        return default

    def _save_state(self):
        encoded = json.dumps(self._state, ensure_ascii=False)
        tmp = self._state_path.with_suffix(".tmp")
        tmp.write_text(encoded, encoding="utf-8")
        tmp.replace(self._state_path)

    def status(self):
        with self._lock:
            connected = {
                kind: self._vaults[kind].load_secret() is not None
                for kind in ("gmail", "google_drive", "notion")
            }
            return {
                "connected": connected,
                "connecting": {k: bool(v) for k, v in self._connecting.items()},
                "auth_urls": {
                    k: (v.get("url") if isinstance(v, dict) else None)
                    for k, v in self._oauth.items()
                },
                "periodic": bool(self._state.get("periodic")),
                "interval_minutes": int(self._state.get("interval_minutes") or DEFAULT_INTERVAL),
                "last_sync": dict(self._state.get("last_sync") or {}),
                "drive_folders": list(self._state.get("drive_folders") or []),
                "notion_pages": list(self._state.get("notion_pages") or []),
                "notion_databases": list(self._state.get("notion_databases") or []),
                "message": self._message,
                "read_only": True,
            }

    def configure_targets(self, payload: dict):
        if not isinstance(payload, dict):
            raise ConnectorLiveError("Configuração inválida.")
        folders = payload.get("drive_folders", self._state.get("drive_folders") or [])
        pages = payload.get("notion_pages", self._state.get("notion_pages") or [])
        databases = payload.get("notion_databases", self._state.get("notion_databases") or [])
        interval = payload.get("interval_minutes", self._state.get("interval_minutes"))
        if (
            not isinstance(folders, list)
            or not isinstance(pages, list)
            or not isinstance(databases, list)
        ):
            raise ConnectorLiveError("Listas de alvos inválidas.")
        if type(interval) is not int or not MIN_INTERVAL <= interval <= MAX_INTERVAL:
            raise ConnectorLiveError("Intervalo de 15 a 1440 minutos.")

        def clean(values):
            picked = [str(v).strip() for v in values if ID_RE.fullmatch(str(v).strip())]
            return picked[:20]
        with self._lock:
            self._state["drive_folders"] = clean(folders)
            self._state["notion_pages"] = clean(pages)
            self._state["notion_databases"] = clean(databases)
            self._state["interval_minutes"] = interval
            self._save_state()
        return self.status()

    def set_periodic(self, enabled: bool):
        if not isinstance(enabled, bool):
            raise ConnectorLiveError("Sinalizador periódico inválido.")
        with self._lock:
            self._state["periodic"] = enabled
            self._save_state()
        return self.status()

    def connect_google(self, kind: str, payload: dict):
        if kind not in {"gmail", "google_drive"}:
            raise ConnectorLiveError("Conector Google inválido.")
        if not isinstance(payload, dict):
            raise ConnectorLiveError("Informe o Client ID do app Desktop.")
        client_id = str(payload.get("client_id") or "").strip()
        secret = str(payload.get("client_secret") or "").strip()
        if not CLIENT_ID.fullmatch(client_id):
            raise ConnectorLiveError(
                "Client ID inválido: ele termina em .apps.googleusercontent.com."
            )
        if secret and not CLIENT_SECRET.fullmatch(secret):
            raise ConnectorLiveError("Segredo do cliente inválido.")
        scope = GMAIL_READONLY_SCOPE if kind == "gmail" else GDRIVE_READONLY_SCOPE
        with self._lock:
            if self._connecting.get(kind):
                raise ConnectorLiveError("Já existe um login em andamento.")
            self._connecting[kind] = True
            self._cancel[kind] = threading.Event()
            cancel = self._cancel[kind]
        thread = threading.Thread(
            target=self._google_work, args=(kind, client_id, secret, scope, cancel), daemon=True
        )
        thread.start()
        return {"message": "Abrindo o login do Google. Autorize só leitura e volte ao Jarvis."}

    def auth_url(self, kind: str):
        with self._lock:
            pending = self._oauth.get(kind) or {}
            return {"url": pending.get("url")}

    def cancel(self, kind: str):
        event = self._cancel.get(kind)
        if event is not None:
            event.set()
        return {"message": "Login cancelado."}

    def _google_work(self, kind, client_id, secret, scope, cancel):
        message = "Conexão não concluída. Nada foi guardado."
        session = None
        kept = False
        try:
            self._vaults[kind].backend()
            callback = self._oauth_factory(
                "google",
                {"client_id": client_id, "writable": False},
                scope=scope,
                message="Retorne ao Jarvis. Nenhuma escrita foi feita por este login.",
            )
            with self._lock:
                self._oauth[kind] = {"url": callback.url}
            code = callback.wait(cancel)
            with self._lock:
                self._oauth[kind] = {}
            status, reply = self._token_http(
                TOKEN_URL,
                {
                    "grant_type": "authorization_code",
                    "code": code,
                    "client_id": client_id,
                    "redirect_uri": callback.redirect_uri,
                    "code_verifier": callback.verifier,
                    **({"client_secret": secret} if secret else {}),
                },
            )
            if status != 200 or not isinstance(reply, dict) or not reply.get("access_token"):
                raise ConnectorLiveError("O Google não concluiu o login.")
            granted = str(reply.get("scope") or scope)
            if kind == "gmail" and "gmail.readonly" not in granted:
                raise ConnectorLiveError("O Google não concedeu gmail.readonly.")
            drive_ok = "drive.readonly" in granted or "drive.metadata.readonly" in granted
            if kind == "google_drive" and not drive_ok:
                raise ConnectorLiveError("O Google não concedeu drive.readonly.")
            session = {
                "access_token": str(reply["access_token"])[:8192],
                "refresh_token": str(reply.get("refresh_token") or "")[:8192],
                "client_id": client_id,
                "client_secret": secret,
                "expires_at": float(self._clock()) + int(reply.get("expires_in") or 3600),
                "scope": granted[:500],
            }
            if cancel.is_set():
                raise ConnectorLiveError("Cancelado.")
            self._vaults[kind].save_secret(session)
            kept = True
            label = "Gmail leitura" if kind == "gmail" else "Drive leitura"
            self.engine.ensure_registered(kind if kind != "google_drive" else "google_drive", label)
            message = "Conta conectada só para leitura. Nada é enviado."
        except Exception as exc:  # noqa: BLE001
            message = str(exc)[:240] if isinstance(exc, ConnectorLiveError) else message
        finally:
            if session is not None and not kept:
                try:
                    self._vaults[kind].forget_secret()
                except Exception:
                    pass
            with self._lock:
                self._connecting[kind] = False
                self._oauth[kind] = {}
                self._message = message

    def connect_notion(self, payload: dict):
        if not isinstance(payload, dict):
            raise ConnectorLiveError("Informe o token da integração Notion.")
        token = str(payload.get("token") or "").strip()
        if not NOTION_TOKEN.fullmatch(token):
            raise ConnectorLiveError("Token Notion inválido.")
        self._vaults["notion"].backend()
        self._vaults["notion"].save_secret({"token": token})
        self.engine.ensure_registered("notion", "Notion leitura")
        self._message = "Notion conectado só para leitura."
        return self.status()

    def disconnect(self, kind: str):
        if kind not in self._vaults:
            raise ConnectorLiveError("Conector inválido.")
        secret = self._vaults[kind].load_secret()
        self._vaults[kind].forget_secret()
        if kind != "notion" and isinstance(secret, dict) and secret.get("refresh_token"):
            try:
                self._token_http(REVOKE_URL, {"token": secret["refresh_token"]})
            except Exception:
                pass
        self._message = "Conexão removida do cofre."
        return self.status()

    def _access_token(self, kind: str) -> str:
        secret = self._vaults[kind].load_secret()
        if not secret:
            raise ConnectorLiveError("Conecte a conta antes de sincronizar.")
        if kind == "notion":
            token = secret.get("token")
            if not isinstance(token, str) or not token:
                raise ConnectorLiveError("Token Notion ausente no cofre.")
            return token
        stale = float(secret.get("expires_at") or 0) - self._clock() < 60
        if stale and secret.get("refresh_token"):
            status, reply = self._token_http(
                TOKEN_URL,
                {
                    "grant_type": "refresh_token",
                    "refresh_token": secret["refresh_token"],
                    "client_id": secret["client_id"],
                    **(
                        {"client_secret": secret["client_secret"]}
                        if secret.get("client_secret")
                        else {}
                    ),
                },
            )
            if status != 200 or not isinstance(reply, dict) or not reply.get("access_token"):
                raise ConnectorLiveError("Não foi possível renovar o acesso.")
            secret["access_token"] = str(reply["access_token"])[:8192]
            secret["expires_at"] = float(self._clock()) + int(reply.get("expires_in") or 3600)
            self._vaults[kind].save_secret(secret)
        token = secret.get("access_token")
        if not isinstance(token, str) or not token:
            raise ConnectorLiveError("Token ausente no cofre.")
        return token

    def _connector_id(self, kind: str) -> str:
        labels = {
            "gmail": "Gmail leitura",
            "google_drive": "Drive leitura",
            "notion": "Notion leitura",
        }
        label = labels[kind]
        row = self.engine.ensure_registered(kind, label)
        return row["id"]

    def sync(self, kind: str, *, max_pages: int = 5) -> dict:
        if kind not in {"gmail", "google_drive", "notion"}:
            raise ConnectorLiveError("Conector inválido.")
        until = self._backoff_until.get(kind, 0)
        if self._clock() < until:
            raise ConnectorLiveError("Aguardando o limite de taxa do provedor.")
        try:
            if kind == "gmail":
                stats = self._sync_gmail(max_pages)
            elif kind == "google_drive":
                stats = self._sync_drive(max_pages)
            else:
                stats = self._sync_notion(max_pages)
        except RateLimited as limited:
            self._backoff_until[kind] = self._clock() + limited.retry_after
            raise ConnectorLiveError(str(limited)) from None
        with self._lock:
            last = dict(self._state.get("last_sync") or {})
            last[kind] = float(self._clock())
            self._state["last_sync"] = last
            self._save_state()
        return stats

    def _sync_gmail(self, max_pages: int) -> dict:
        token = self._access_token("gmail")
        cid = self._connector_id("gmail")

        def fetch_page(cursor: str) -> dict:
            query = {"maxResults": "10"}
            if cursor:
                query["pageToken"] = cursor
            status, listing = self._http("GET", GMAIL_LIST + "?" + urlencode(query), token=token)
            if status != 200 or not isinstance(listing, dict):
                raise ConnectorLiveError("Lista do Gmail inválida.")
            items = []
            for entry in listing.get("messages") or []:
                if not isinstance(entry, dict) or not entry.get("id"):
                    continue
                mid = str(entry["id"])
                if not ID_RE.fullmatch(mid):
                    continue
                st, message = self._http(
                    "GET", GMAIL_GET + mid + "?format=raw", token=token
                )
                if st != 200 or not isinstance(message, dict):
                    continue
                raw_b64 = message.get("raw")
                if not isinstance(raw_b64, str):
                    # metadata fallback
                    headers = {
                        h.get("name"): h.get("value")
                        for h in ((message.get("payload") or {}).get("headers") or [])
                        if isinstance(h, dict)
                    }
                    items.append(
                        {
                            "external_id": mid,
                            "title": str(headers.get("Subject") or "(sem assunto)")[:400],
                            "body_text": str(message.get("snippet") or "")[:2000],
                            "author": str(headers.get("From") or "")[:200],
                            "item_timestamp": str(headers.get("Date") or "")[:80],
                            "untrusted_content": True,
                        }
                    )
                    continue
                import base64

                padded = raw_b64 + "=" * (-len(raw_b64) % 4)
                raw = base64.urlsafe_b64decode(padded.encode())
                parsed = parse_mime_email(raw, external_id=mid)
                items.append(parsed)
            nxt = listing.get("nextPageToken") or ""
            return {"items": items, "next_cursor": str(nxt), "has_more": bool(nxt)}

        return sync_gmail_pages(self.engine, cid, fetch_page, max_pages=max_pages)

    def _sync_drive(self, max_pages: int) -> dict:
        folders = list(self._state.get("drive_folders") or [])
        if not folders:
            raise ConnectorLiveError("Informe ao menos uma pasta autorizada do Drive.")
        token = self._access_token("google_drive")
        cid = self._connector_id("google_drive")
        folder_cycle = {"i": 0}

        def fetch_page(cursor: str) -> dict:
            folder = folders[min(folder_cycle["i"], len(folders) - 1)]
            query = {
                "q": f"'{folder}' in parents and trashed = false",
                "pageSize": "10",
                "fields": (
                    "nextPageToken,files(id,name,mimeType,parents,size,"
                    "modifiedTime,webViewLink,owners)"
                ),
            }
            page_token = cursor.split("|", 1)[-1] if cursor else ""
            if page_token:
                query["pageToken"] = page_token
            status, listing = self._http("GET", DRIVE_FILES + "?" + urlencode(query), token=token)
            if status != 200 or not isinstance(listing, dict):
                raise ConnectorLiveError("Lista do Drive inválida.")
            files = []
            for entry in listing.get("files") or []:
                if not isinstance(entry, dict):
                    continue
                owners = entry.get("owners") or []
                owner = ""
                if owners and isinstance(owners[0], dict):
                    owner = str(owners[0].get("displayName") or "")[:200]
                files.append(
                    {**entry, "owner": owner, "text_content": str(entry.get("name") or "")}
                )
            nxt = listing.get("nextPageToken")
            if nxt:
                return {"files": files, "nextPageToken": f"{folder}|{nxt}"}
            folder_cycle["i"] += 1
            if folder_cycle["i"] < len(folders):
                return {"files": files, "nextPageToken": f"{folders[folder_cycle['i']]}|"}
            return {"files": files, "nextPageToken": None, "newStartPageToken": ""}

        return sync_gdrive_authorized(
            self.engine, cid, fetch_page, allowed_folder_ids=folders, max_pages=max_pages
        )

    def _sync_notion(self, max_pages: int) -> dict:
        pages = list(self._state.get("notion_pages") or [])
        databases = list(self._state.get("notion_databases") or [])
        if not pages and not databases:
            raise ConnectorLiveError("Informe páginas ou bancos autorizados do Notion.")
        token = self._access_token("notion")
        cid = self._connector_id("notion")
        headers = {"Notion-Version": "2022-06-28"}
        targets = [("database", item) for item in databases] + [("page", item) for item in pages]
        index = {"i": 0}

        def fetch_page(cursor: str) -> dict:
            if index["i"] >= len(targets):
                return {"results": [], "has_more": False, "next_cursor": cursor}
            kind, ident = targets[index["i"]]
            if kind == "database":
                body = {"page_size": 10}
                if cursor:
                    body["start_cursor"] = cursor
                status, listing = self._http(
                    "POST",
                    NOTION_API + f"databases/{ident}/query",
                    token=token,
                    body=body,
                    extra_headers=headers,
                )
                if status != 200 or not isinstance(listing, dict):
                    raise ConnectorLiveError("Consulta Notion inválida.")
                results = listing.get("results") or []
                if listing.get("has_more") and listing.get("next_cursor"):
                    return {
                        "results": results,
                        "has_more": True,
                        "next_cursor": listing.get("next_cursor"),
                    }
                index["i"] += 1
                more = index["i"] < len(targets)
                return {"results": results, "has_more": more, "next_cursor": "" if more else cursor}
            status, page = self._http(
                "GET", NOTION_API + f"pages/{ident}", token=token, extra_headers=headers
            )
            if status != 200 or not isinstance(page, dict):
                raise ConnectorLiveError("Página Notion inválida.")
            index["i"] += 1
            more = index["i"] < len(targets)
            return {"results": [page], "has_more": more, "next_cursor": ""}

        return sync_notion_authorized(
            self.engine,
            cid,
            fetch_page,
            allowed_page_ids=pages,
            allowed_database_ids=databases,
            max_pages=max_pages,
        )

    def tick(self):
        """Sync periódico opt-in; uma conta por ciclo, sem repetir falha na hora."""
        with self._lock:
            if not self._state.get("periodic"):
                return None
            interval = int(self._state.get("interval_minutes") or DEFAULT_INTERVAL) * 60
            last = dict(self._state.get("last_sync") or {})
        now = float(self._clock())
        for kind in ("gmail", "google_drive", "notion"):
            if self._vaults[kind].load_secret() is None:
                continue
            previous = float(last.get(kind) or 0)
            if now - previous < interval:
                continue
            try:
                return {"kind": kind, "stats": self.sync(kind, max_pages=3)}
            except ConnectorLiveError:
                with self._lock:
                    stamp = dict(self._state.get("last_sync") or {})
                    stamp[kind] = now
                    self._state["last_sync"] = stamp
                    self._save_state()
                return {"kind": kind, "error": True}
        return None
