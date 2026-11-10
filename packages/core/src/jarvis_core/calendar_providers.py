"""Fixed-host calendar adapters. No pagination, redirects or automatic retries."""

import html
import json
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

PROVIDERS = {"google", "outlook"}
BASES = {
    "google": "https://www.googleapis.com/calendar/v3/calendars/primary/events",
    "outlook": "https://graph.microsoft.com/v1.0/me/calendar/events",
}
TOKEN_URLS = {
    "google": "https://oauth2.googleapis.com/token",
    "outlook": "https://login.microsoftonline.com/common/oauth2/v2.0/token",
}
AUTH_URLS = {
    "google": "https://accounts.google.com/o/oauth2/v2/auth",
    "outlook": "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
}


def scopes(provider, writable):
    if provider == "google":
        return "openid email https://www.googleapis.com/auth/calendar.events" + (
            "" if writable else ".readonly"
        )
    if provider == "outlook":
        return "openid offline_access User.Read Calendars." + ("ReadWrite" if writable else "Read")
    raise ValueError("Provedor inválido.")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(method, url, *, token=None, body=None, form=None, etag=None):
    """URLs are built internally, never from response links or user-provided endpoints."""
    allowed = (
        tuple(BASES.values())
        + tuple(TOKEN_URLS.values())
        + (
            "https://openidconnect.googleapis.com/v1/userinfo",
            "https://graph.microsoft.com/v1.0/me?",
            "https://graph.microsoft.com/v1.0/me/calendar/calendarView?",
        )
    )
    if not any(
        url == prefix
        or url.startswith(prefix + "/")
        or url.startswith(prefix + "?")
        or (prefix.endswith("?") and url.startswith(prefix))
        for prefix in allowed
    ):
        raise ValueError("Destino não permitido.")
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if etag:
        if not isinstance(etag, str) or len(etag) > 1024 or any(ord(c) < 32 for c in etag):
            raise ValueError("ETag inválido.")
        headers["If-Match"] = etag
    if "graph.microsoft.com" in url:
        headers["Prefer"] = 'outlook.timezone="UTC", outlook.body-content-type="text"'
    data = None
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    if form is not None:
        data = urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    try:
        with build_opener(NoRedirect()).open(
            Request(url, data=data, headers=headers, method=method), timeout=10
        ) as response:
            raw = response.read(2 * 1024 * 1024 + 1)
            if len(raw) > 2 * 1024 * 1024:
                raise ValueError("Resposta excede o limite.")
            return response.status, json.loads(raw) if raw else {}
    except HTTPError as error:
        with error:
            return error.code, {}  # Never echo provider bodies, codes or tokens to logs/UI.


def utc(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 50:
        raise ValueError("Horário remoto inválido.")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)  # Graph requested in UTC.
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def bounded(value, limit):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError("Campo remoto excede o limite.")
    return value


class PlainText(HTMLParser):
    def __init__(self, value):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.feed(value)

    def handle_data(self, data):
        self.parts.append(data)


def event(provider, raw):
    if not isinstance(raw, dict):
        raise ValueError("Evento remoto inválido.")
    identifier = bounded(raw.get("id"), 2048)
    if not identifier:
        raise ValueError("Evento sem identificador.")
    if provider == "google":
        start, end = raw.get("start", {}), raw.get("end", {})
        timed = "dateTime" in start and "dateTime" in end
        title = bounded(raw.get("summary", "Sem título"), 1000)
        body = "".join(PlainText(bounded(raw.get("description", ""), 10000)).parts)
        location, etag = raw.get("location", ""), raw.get("etag", "")
        editable = (
            timed
            and not raw.get("recurrence")
            and not raw.get("recurringEventId")
            and not raw.get("attendees")
            and not raw.get("conferenceData")
            and raw.get("organizer", {}).get("self") is True
            and raw.get("eventType", "default") == "default"
            and raw.get("status") != "cancelled"
        )
        first, last = (
            start.get("dateTime", start.get("date", "")),
            end.get("dateTime", end.get("date", "")),
        )
    else:
        start, end = raw.get("start", {}), raw.get("end", {})
        timed = not raw.get("isAllDay", False)
        title = bounded(raw.get("subject", "Sem título"), 1000)
        body = bounded(raw.get("body", {}).get("content", ""), 10000)
        if raw.get("body", {}).get("contentType", "text").lower() == "html":
            body = "".join(PlainText(body).parts)
        location, etag = raw.get("location", {}).get("displayName", ""), raw.get("@odata.etag", "")
        editable = (
            timed
            and raw.get("type") == "singleInstance"
            and raw.get("isOrganizer") is True
            and not raw.get("attendees")
            and not raw.get("isOnlineMeeting")
            and not raw.get("isCancelled")
        )
        first, last = start.get("dateTime", ""), end.get("dateTime", "")
    return {
        "id": identifier,
        "title": title,
        "body": body,
        "location": bounded(location, 1000),
        "start": utc(first) if timed else bounded(first, 50),
        "end": utc(last) if timed else bounded(last, 50),
        "etag": bounded(etag, 1024),
        "editable": bool(
            editable and etag and len(title) <= 200 and len(body) <= 2000 and len(location) <= 300
        ),
        "reason": "Somente evento simples, próprio, com horário, ETag e sem participantes/reunião.",
    }


def payload(provider, spec, operation_id=None):
    if provider == "google":
        body = {
            "summary": spec["title"],
            "description": html.escape(spec["body"]),
            "location": spec["location"],
            "start": {"dateTime": spec["start"]},
            "end": {"dateTime": spec["end"]},
        }
        if operation_id:
            body.update(id=operation_id, reminders={"useDefault": False})
        return body
    body = {
        "subject": spec["title"],
        "body": {"contentType": "text", "content": spec["body"]},
        "location": {"displayName": spec["location"]},
        "start": {"dateTime": spec["start"].rstrip("Z"), "timeZone": "UTC"},
        "end": {"dateTime": spec["end"].rstrip("Z"), "timeZone": "UTC"},
    }
    if operation_id:
        body.update(transactionId=operation_id, isReminderOn=False)
    return body


def tokens(provider, config, response):
    access = bounded(response.get("access_token"), 8192)
    refresh = bounded(response.get("refresh_token", config.get("refresh_token", "")), 8192)
    lifetime = response.get("expires_in")
    if (
        not access
        or response.get("token_type", "").lower() != "bearer"
        or type(lifetime) is not int
        or not 60 <= lifetime <= 86400
    ):
        raise ValueError("Credencial OAuth inválida.")
    granted = response.get("scope")
    permission = scopes(provider, config["writable"]).split()[-1]
    if granted is not None:
        granted_scopes = {
            scope.removeprefix("https://graph.microsoft.com/")
            for scope in bounded(granted, 2000).split()
        }
        acceptable = {permission}
        if not config["writable"]:
            acceptable.add(
                permission.removesuffix(".readonly")
                if provider == "google"
                else "Calendars.ReadWrite"
            )
        if not granted_scopes.intersection(acceptable):
            raise ValueError("Permissão de calendário não concedida.")
    return {
        **config,
        "access_token": access,
        "refresh_token": refresh,
        "expires_at": time.time() + lifetime,
    }


def execute(value, http=request):
    provider = value["provider"]
    if provider not in PROVIDERS:
        raise ValueError("Provedor inválido.")
    connection = dict(value["connection"])
    if value["kind"] == "exchange":
        form = {
            "client_id": connection["client_id"],
            "code": value["code"],
            "code_verifier": value["verifier"],
            "grant_type": "authorization_code",
            "redirect_uri": value["redirect_uri"],
        }
        if provider == "google" and connection.get("client_secret"):
            form["client_secret"] = connection["client_secret"]
        if provider == "outlook":
            form["scope"] = scopes(provider, connection["writable"])
        code, response = http("POST", TOKEN_URLS[provider], form=form)
        if code != 200:
            raise ValueError("Troca OAuth recusada; confira cadastro, consentimento e credenciais.")
        connection = tokens(provider, connection, response)
        url = (
            "https://openidconnect.googleapis.com/v1/userinfo"
            if provider == "google"
            else "https://graph.microsoft.com/v1.0/me?$select=id,displayName,mail,userPrincipalName"
        )
        code, identity = http("GET", url, token=connection["access_token"])
        if code != 200:
            raise ValueError("Não foi possível verificar a identidade da conta.")
        connection["subject"] = bounded(identity.get("sub" if provider == "google" else "id"), 256)
        connection["label"] = bounded(
            identity.get("email")
            if provider == "google"
            else identity.get("mail") or identity.get("userPrincipalName"),
            300,
        )
        return {"connection": connection}
    if connection["expires_at"] <= time.time() + 60:
        if not connection.get("refresh_token"):
            raise ValueError("Conexão expirada; conecte novamente.")
        form = {
            "client_id": connection["client_id"],
            "refresh_token": connection["refresh_token"],
            "grant_type": "refresh_token",
        }
        if provider == "google" and connection.get("client_secret"):
            form["client_secret"] = connection["client_secret"]
        if provider == "outlook":
            form["scope"] = scopes(provider, connection["writable"])
        code, response = http("POST", TOKEN_URLS[provider], form=form)
        if code != 200:
            raise ValueError("Renovação OAuth recusada; reconecte. Sem repetição automática.")
        connection = tokens(provider, connection, response)
    base, action = BASES[provider], value["action"]
    token = connection["access_token"]
    if action == "list":
        query = value["query"]
        if provider == "google":
            url = (
                base
                + "?"
                + urlencode(
                    {
                        "timeMin": query["start"],
                        "timeMax": query["end"],
                        "maxResults": 50,
                        "singleEvents": "true",
                        "orderBy": "startTime",
                        "timeZone": "UTC",
                    }
                )
            )
        else:
            url = "https://graph.microsoft.com/v1.0/me/calendar/calendarView?" + urlencode(
                {"startDateTime": query["start"], "endDateTime": query["end"], "$top": 50}
            )
        code, response = http("GET", url, token=token)
        if code != 200:
            raise ValueError("Consulta recusada (conta/permissão/limite); sem retry.")
        items = response.get("items" if provider == "google" else "value")
        if not isinstance(items, list) or len(items) > 50:
            raise ValueError("Lista remota inválida.")
        return {
            "connection": connection,
            "events": [event(provider, item) for item in items],
            "partial": bool(response.get("nextPageToken") or response.get("@odata.nextLink")),
        }
    if action not in {"create", "update", "delete"} or not connection["writable"]:
        raise ValueError("Alteração não autorizada.")
    if action == "create":
        body = payload(provider, value["spec"], value["operation_id"])
        url = base + ("?sendUpdates=none" if provider == "google" else "")
        code, response = http("POST", url, token=token, body=body)
        if code not in {200, 201}:
            raise ValueError("Criação não confirmada. Confira calendário antes de repetir.")
        identifier = bounded(response.get("id"), 2048)
        if provider == "google" and identifier != value["operation_id"]:
            raise ValueError("Identificador de criação divergiu; confira calendário.")
    else:
        original = value["original"]
        identifier = original["id"]
        url = base + "/" + quote(identifier, safe="")
        code, current = http("GET", url, token=token)
        if code != 200 or event(provider, current) != original or not original["editable"]:
            raise ValueError(
                "Evento mudou/indisponível; nenhuma alteração enviada. Consulte novamente."
            )
        changes = None
        if action == "update":
            all_fields = payload(provider, value["spec"])
            mapping = (
                {
                    "summary": "title",
                    "description": "body",
                    "location": "location",
                    "start": "start",
                    "end": "end",
                }
                if provider == "google"
                else {
                    "subject": "title",
                    "body": "body",
                    "location": "location",
                    "start": "start",
                    "end": "end",
                }
            )
            changes = {
                key: field
                for key, field in all_fields.items()
                if value["spec"][mapping[key]] != original[mapping[key]]
            }
            if not changes:
                raise ValueError("Nenhum campo mudou; nenhuma escrita enviada.")
        code, _ = http(
            "DELETE" if action == "delete" else "PATCH",
            url + ("?sendUpdates=none" if provider == "google" else ""),
            token=token,
            etag=original["etag"],
            body=changes,
        )
        if code not in ({204} if action == "delete" else {200}):
            raise ValueError("Alteração recusada/não confirmada; confira calendário. Sem retry.")
    code, response = http("GET", base + "/" + quote(identifier, safe=""), token=token)
    if action == "delete":
        tombstone = (
            provider == "google"
            and code == 200
            and response.get("id") == identifier
            and response.get("status") == "cancelled"
        )
        if code not in {404, 410} and not tombstone:
            raise ValueError("Exclusão não verificada; confira calendário antes de repetir.")
    else:
        if code != 200:
            raise ValueError("Evento enviado, mas releitura indisponível; resultado incerto.")
        checked = event(provider, response)
        if any(
            checked[key] != value["spec"][key]
            for key in ("title", "body", "location", "start", "end")
        ):
            raise ValueError("Evento enviado, mas dados relidos divergem; resultado incerto.")
    return {"connection": connection, "remote_id": identifier, "verified": True}
