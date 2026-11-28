"""Fixed-host calendar adapters. No pagination, redirects or automatic retries."""

import html
import json
import re
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import calendar_sync

PROVIDERS = {"google", "outlook"}
RESPONSES = ("accepted", "declined", "tentative")
GOOGLE_WRITABLE_ROLES = {"writer", "owner"}
MAX_ATTENDEES = 200
MAX_CALENDARS = 50
GOOGLE_CALENDAR_ID = re.compile(r"[A-Za-z0-9_.@#+-]{3,200}")
OUTLOOK_CALENDAR_ID = re.compile(r"[A-Za-z0-9_=+/-]{1,400}")
SECONDARY_REASON = "Calendário não principal sem permissão de edição."
# Secondary calendar paths are built internally from a validated id; no links are followed.
_SECONDARY_URLS = (
    re.compile(
        r"https://www\.googleapis\.com/calendar/v3/calendars/[A-Za-z0-9_.@%#+-]{3,400}"
        r"/events(\?[^#]*)?"
    ),
    re.compile(
        r"https://www\.googleapis\.com/calendar/v3/calendars/[A-Za-z0-9_.@%#+-]{3,400}"
        r"/events/[A-Za-z0-9_.~%-]{1,6200}(\?sendUpdates=none)?"
    ),
    re.compile(
        r"https://graph\.microsoft\.com/v1\.0/me/calendars/[A-Za-z0-9_.%-]{1,600}"
        r"/calendarView\?[^#]*"
    ),
    re.compile(r"https://graph\.microsoft\.com/v1\.0/me/calendars/[A-Za-z0-9_.%-]{1,600}/events"),
    re.compile(
        r"https://graph\.microsoft\.com/v1\.0/me/calendars/[A-Za-z0-9_.%-]{1,600}"
        r"/events/[A-Za-z0-9_.~%-]{1,6200}"
    ),
    re.compile(r"https://graph\.microsoft\.com/v1\.0/me/calendars\?[^#]*"),
)
GOOGLE_RESPONSE = {
    "needsAction": "needsAction",
    "accepted": "accepted",
    "declined": "declined",
    "tentative": "tentative",
}
OUTLOOK_RESPONSE = {
    "none": "needsAction",
    "notResponded": "needsAction",
    "accepted": "accepted",
    "declined": "declined",
    "tentativelyAccepted": "tentative",
}
OUTLOOK_VERB = {"accepted": "accept", "declined": "decline", "tentative": "tentativelyAccept"}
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
        # The calendar list scope (phase 15.3) only reads names and roles; the events scope
        # stays last because ``tokens`` checks it as the granted permission.
        return (
            "openid email https://www.googleapis.com/auth/calendar.calendarlist.readonly "
            "https://www.googleapis.com/auth/calendar.events" + ("" if writable else ".readonly")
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
            calendar_sync.GOOGLE_CALENDAR_LIST + "?",
            calendar_sync.OUTLOOK_DELTA + "?",
        )
    )
    parsed_path = urlsplit(url).path
    lower_url = url.lower()
    if ".." in parsed_path or "%2e" in lower_url or "%2f.." in lower_url:
        raise ValueError("Destino não permitido.")
    secondary_match = any(pattern.fullmatch(url) for pattern in _SECONDARY_URLS)
    if secondary_match:
        if parsed_path.startswith("/calendar/v3/calendars/"):
            cal_segment = parsed_path.split("/")[4]
            if "%2f" in cal_segment.lower():
                raise ValueError("Destino não permitido.")
        elif parsed_path.endswith("/events") and "/me/calendars/" in parsed_path and method != "POST":
            raise ValueError("Destino não permitido.")
    if not any(
        url == prefix
        or url.startswith(prefix + "/")
        or url.startswith(prefix + "?")
        or (prefix.endswith("?") and url.startswith(prefix))
        for prefix in allowed
    ) and not secondary_match:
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
        if url.startswith(calendar_sync.OUTLOOK_DELTA + "?"):
            headers["Prefer"] += ", odata.maxpagesize=50"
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


def invitation(provider, raw):
    """The user's own answer to an invitation they received, or ``None`` when none can be given.

    Only the user's own response is ever exposed: no organizer, guest or contact data."""
    if provider == "google":
        attendees = raw.get("attendees")
        if (
            not isinstance(attendees, list)
            or not 1 <= len(attendees) <= MAX_ATTENDEES
            or raw.get("organizer", {}).get("self") is True
            or raw.get("status") == "cancelled"
        ):
            return None
        mine = [a for a in attendees if isinstance(a, dict) and a.get("self") is True]
        status = GOOGLE_RESPONSE.get(mine[0].get("responseStatus")) if len(mine) == 1 else None
    else:
        answer = raw.get("responseStatus")
        if raw.get("isOrganizer") is not False or raw.get("isCancelled") or raw.get("isDraft"):
            return None
        status = OUTLOOK_RESPONSE.get(answer.get("response")) if isinstance(answer, dict) else None
    return {"status": status, "can_respond": True} if status else None


def recurrence_text(provider, raw):
    """A short, bounded, read-only description of a series' repeat rule ('' for other events)."""
    rule = raw.get("recurrence")
    if provider == "google":
        if not isinstance(rule, list) or not rule:
            return ""
        return bounded("; ".join(bounded(item, 300) for item in rule[:5]), 1000)
    if not isinstance(rule, dict):
        return ""
    pattern, span = rule.get("pattern") or {}, rule.get("range") or {}
    if not isinstance(pattern, dict) or not isinstance(span, dict):
        return ""
    parts = [
        f"{key}={pattern[key]}"
        for key in ("type", "interval", "daysOfWeek", "dayOfMonth", "month", "index")
        if key in pattern
    ] + [
        f"range.{key}={span[key]}"
        for key in ("type", "startDate", "endDate", "numberOfOccurrences")
        if key in span
    ]
    return bounded("; ".join(str(part) for part in parts), 1000)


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
        suitable = (
            timed
            and not raw.get("attendees")
            and not raw.get("conferenceData")
            and raw.get("organizer", {}).get("self") is True
            and raw.get("eventType", "default") == "default"
            and raw.get("status") != "cancelled"
        )
        own = suitable and not raw.get("recurrence")
        member = raw.get("recurringEventId")
        series = {"master_id": bounded(member, 2048)} if member else None
        editable, occurrence = own and not member, own and bool(member)
        master = suitable and bool(raw.get("recurrence")) and not member
        # Phase 16.1: your own single meeting with guests; editing or deleting notifies them.
        hosted = (
            timed
            and bool(raw.get("attendees"))
            and not raw.get("conferenceData")
            and raw.get("organizer", {}).get("self") is True
            and raw.get("eventType", "default") == "default"
            and raw.get("status") != "cancelled"
            and not raw.get("recurrence")
            and not member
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
        own = (
            timed
            and raw.get("isOrganizer") is True
            and not raw.get("attendees")
            and not raw.get("isOnlineMeeting")
            and not raw.get("isCancelled")
        )
        kind = raw.get("type")
        master = own and kind == "seriesMaster"
        member = raw.get("seriesMasterId") if kind in {"occurrence", "exception"} else None
        series = {"master_id": bounded(member, 2048)} if member else None
        editable = own and kind == "singleInstance"
        hosted = (
            timed
            and raw.get("isOrganizer") is True
            and bool(raw.get("attendees"))
            and not raw.get("isOnlineMeeting")
            and not raw.get("isCancelled")
            and kind == "singleInstance"
        )
        occurrence = own and bool(member)  # ``member`` is set only for occurrences/exceptions
        first, last = start.get("dateTime", ""), end.get("dateTime", "")
    guests = guest_addresses(provider, raw) if hosted else []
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
        "series": series,
        "series_editable": bool(
            occurrence and etag and len(title) <= 200 and len(body) <= 2000 and len(location) <= 300
        ),
        "master_editable": bool(
            master and etag and len(title) <= 200 and len(body) <= 2000 and len(location) <= 300
        ),
        "recurrence": recurrence_text(provider, raw),
        "guests": guests,
        "guest_editable": bool(
            hosted
            and guests
            and len(guests) <= MAX_INVITEES
            and etag
            and len(title) <= 200
            and len(body) <= 2000
            and len(location) <= 300
        ),
        "reason": "Somente evento simples, próprio, com horário, ETag e sem participantes/reunião.",
        "rsvp": invitation(provider, raw),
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


MAX_INVITEES = 20
INVITEE = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]{0,62}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,62}[A-Za-z0-9])?)+")


def invitees(raw, own=""):
    """Phase 15.4: 1–20 distinct e-mail addresses, never the account itself."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_INVITEES:
        raise ValueError(f"Informe de 1 a {MAX_INVITEES} convidados.")
    found = []
    for item in raw:
        address = item.strip() if isinstance(item, str) else ""
        if len(address) > 254 or not INVITEE.fullmatch(address):
            raise ValueError("Endereço de e-mail de convidado inválido.")
        if address.casefold() == (own or "").casefold():
            raise ValueError("Você já é o organizador; não se inclua como convidado.")
        if address.casefold() in {value.casefold() for value in found}:
            raise ValueError("Convidado repetido.")
        found.append(address)
    return found


def invite_payload(provider, spec, addresses, operation_id):
    body = payload(provider, spec, operation_id)
    if provider == "google":
        body["attendees"] = [{"email": address} for address in addresses]
    else:
        body["attendees"] = [
            {"emailAddress": {"address": address}, "type": "required"} for address in addresses
        ]
    return body


def guest_addresses(provider, raw):
    """Phase 16.1: the guests of a meeting you organize (never yourself), at most 50."""
    items = raw.get("attendees") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return []
    found = []
    for item in items[:50]:
        if not isinstance(item, dict):
            continue
        if provider == "google":
            if item.get("self") is True or item.get("organizer") is True:
                continue
            address = item.get("email", "")
        else:
            address = (item.get("emailAddress") or {}).get("address", "")
        address = bounded(address, 254).casefold()
        if INVITEE.fullmatch(address) and address not in found:
            found.append(address)
    return sorted(found)


def attendee_addresses(provider, raw):
    items = raw.get("attendees") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return []
    if provider == "google":
        return sorted(str(item.get("email", "")).casefold() for item in items if isinstance(item, dict))
    return sorted(
        str((item.get("emailAddress") or {}).get("address", "")).casefold()
        for item in items
        if isinstance(item, dict)
    )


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


def respond(provider, value, original, current, url, token, http, connection):
    """Change only the user's own answer, then re-read and compare before claiming success."""
    answer, notify = value["response"], value["notify"]
    if answer not in RESPONSES or type(notify) is not bool or answer == original["rsvp"]["status"]:
        raise ValueError("Resposta inválida; nenhuma alteração enviada.")
    if provider == "google":
        attendees = []
        for item in current["attendees"]:
            item = dict(item)
            if item.get("self") is True:
                item["responseStatus"] = answer
            attendees.append(item)
        code, _ = http(
            "PATCH",
            url + "?sendUpdates=" + ("all" if notify else "none"),
            token=token,
            etag=original["etag"],
            body={"attendees": attendees},
        )
        accepted = code == 200
    else:
        code, _ = http(
            "POST",
            url + "/" + OUTLOOK_VERB[answer],
            token=token,
            body={"comment": "", "sendResponse": notify},
        )
        accepted = code in {200, 202, 204}
    if not accepted:
        raise ValueError("Resposta recusada/não confirmada; confira o convite. Sem retry.")
    code, after = http("GET", url, token=token)
    if code != 200:
        raise ValueError("Resposta enviada, mas releitura indisponível; resultado incerto.")
    checked = event(provider, after)
    if (checked.get("rsvp") or {}).get("status") != answer or any(
        checked[key] != original[key] for key in ("id", "title", "start", "end")
    ):
        raise ValueError("Resposta enviada, mas o convite relido diverge; resultado incerto.")
    return {"connection": connection, "remote_id": original["id"], "verified": True}


def valid_calendar_id(provider, identifier):
    if not isinstance(identifier, str) or ".." in identifier:
        return False
    pattern = GOOGLE_CALENDAR_ID if provider == "google" else OUTLOOK_CALENDAR_ID
    return bool(pattern.fullmatch(identifier))


def calendar_events_base(provider, calendar):
    """The events collection URL of the principal or a validated secondary calendar."""
    if calendar is None:
        return BASES[provider]
    identifier = calendar.get("id") if isinstance(calendar, dict) else None
    if not valid_calendar_id(provider, identifier):
        raise ValueError("Calendário inválido.")
    encoded = quote(identifier, safe="")
    if provider == "google":
        return f"https://www.googleapis.com/calendar/v3/calendars/{encoded}/events"
    return f"https://graph.microsoft.com/v1.0/me/calendars/{encoded}/events"


def calendar_url(provider, calendar, query):
    """The events URL of a secondary calendar; ``None`` means the principal calendar."""
    if calendar is None:
        return None
    identifier = calendar["id"]
    if not valid_calendar_id(provider, identifier):
        raise ValueError("Calendário inválido.")
    if provider == "google":
        params = {
            "timeMin": query["start"],
            "timeMax": query["end"],
            "maxResults": 50,
            "singleEvents": "true",
            "orderBy": "startTime",
            "timeZone": "UTC",
        }
        return (
            "https://www.googleapis.com/calendar/v3/calendars/"
            + quote(identifier, safe="")
            + "/events?"
            + urlencode(params)
        )
    return (
        "https://graph.microsoft.com/v1.0/me/calendars/"
        + quote(identifier, safe="")
        + "/calendarView?"
        + urlencode({"startDateTime": query["start"], "endDateTime": query["end"], "$top": 50})
    )


def calendar_catalog(raw):
    """Normalised Outlook calendars: id, name and whether the account may edit it."""
    if not isinstance(raw, list) or len(raw) > MAX_CALENDARS:
        raise ValueError("Lista de calendários inválida.")
    found = []
    for item in raw:
        if not isinstance(item, dict) or not valid_calendar_id("outlook", item.get("id")):
            raise ValueError("Calendário remoto inválido.")
        found.append(
            {
                "id": item["id"],
                "name": bounded(item.get("name", "Sem nome"), 300) or "Sem nome",
                "default": item.get("isDefaultCalendar") is True,
                "can_edit": item.get("canEdit") is True,
            }
        )
    return found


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
    if action == "calendars" and provider == "google":
        listed = calendar_sync.google_calendars(
            http, token, valid_id=valid_calendar_id, bounded=bounded, limit=MAX_CALENDARS
        )
        return {"connection": connection, **listed}
    if action == "sync":
        try:
            changes = calendar_sync.sync(
                provider, value["query"], value.get("sync_token"), http, token, normalize=event
            )
        except calendar_sync.SyncExpired as exc:
            return {"connection": connection, "expired": True, "message": str(exc)}
        return {"connection": connection, **changes}
    if action == "calendars":
        if provider != "outlook":
            raise ValueError("A lista de calendários não está disponível para este provedor.")
        url = "https://graph.microsoft.com/v1.0/me/calendars?" + urlencode(
            {"$select": "id,name,canEdit,isDefaultCalendar", "$top": MAX_CALENDARS}
        )
        code, response = http("GET", url, token=token)
        if code != 200:
            raise ValueError("Lista de calendários recusada (permissão/limite); sem retry.")
        return {
            "connection": connection,
            "calendars": calendar_catalog(response.get("value")),
            "partial": bool(response.get("@odata.nextLink")),
        }
    if action == "series":
        master_id = bounded(value.get("master_id"), 2048)
        if not master_id:
            raise ValueError("Série inválida.")
        code, raw = http("GET", base + "/" + quote(master_id, safe=""), token=token)
        if code != 200:
            raise ValueError("Série indisponível; nenhuma leitura confirmada.")
        master = event(provider, raw)
        if master["id"] != master_id or not master["master_editable"]:
            raise ValueError("Esta série não pode ser editada por aqui.")
        return {"connection": connection, "master": master}
    if action == "list":
        query = value["query"]
        secondary = calendar_url(provider, value.get("calendar"), query)
        if secondary is not None:
            code, response = http("GET", secondary, token=token)
            if code != 200:
                raise ValueError("Consulta recusada (conta/permissão/limite); sem retry.")
            items = response.get("items" if provider == "google" else "value")
            if not isinstance(items, list) or len(items) > 50:
                raise ValueError("Lista remota inválida.")
            can_edit = (
                response.get("accessRole") in GOOGLE_WRITABLE_ROLES
                if provider == "google"
                else value["calendar"].get("can_edit") is True
            )
            events = []
            for item in items:
                shown = event(provider, item)
                shown.update(series_editable=False, master_editable=False, rsvp=None)
                if not can_edit:
                    shown.update(editable=False, reason=SECONDARY_REASON)
                events.append(shown)
            return {
                "connection": connection,
                "events": events,
                "partial": bool(response.get("nextPageToken") or response.get("@odata.nextLink")),
                "can_edit": can_edit,
            }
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
    if action not in {"create", "invite", "update", "delete", "respond"} or not connection["writable"]:
        raise ValueError("Alteração não autorizada.")
    calendar = value.get("calendar")
    if calendar is not None:
        if action == "respond" or value.get("scope") in {"occurrence", "series"}:
            raise ValueError("Operação permitida somente no calendário principal.")
        if calendar.get("can_edit") is not True:
            raise ValueError(SECONDARY_REASON)
        target_base = calendar_events_base(provider, calendar)
    else:
        target_base = base
    if action == "invite" and calendar is not None:
        raise ValueError("Convites só pelo calendário principal.")
    if action in {"create", "invite"}:
        if action == "invite":
            # The only path that e-mails other people: Google is told to notify all of them;
            # Outlook always sends the invitation when the event has attendees.
            body = invite_payload(provider, value["spec"], value["attendees"], value["operation_id"])
            url = target_base + ("?sendUpdates=all" if provider == "google" else "")
        else:
            body = payload(provider, value["spec"], value["operation_id"])
            url = target_base + ("?sendUpdates=none" if provider == "google" else "")
        code, response = http("POST", url, token=token, body=body)
        if code not in {200, 201}:
            raise ValueError("Criação não confirmada. Confira calendário antes de repetir.")
        identifier = bounded(response.get("id"), 2048)
        if provider == "google" and identifier != value["operation_id"]:
            raise ValueError("Identificador de criação divergiu; confira calendário.")
    else:
        original = value["original"]
        identifier = original["id"]
        url = target_base + "/" + quote(identifier, safe="")
        code, current = http("GET", url, token=token)
        if action == "respond":
            permitted = (original.get("rsvp") or {}).get("can_respond") is True
        elif action == "update" and value.get("scope") == "series":
            permitted = original.get("master_editable") is True
        elif action == "delete" and value.get("scope") == "occurrence":
            permitted = original.get("series_editable") is True
        elif action == "delete" and value.get("scope") == "series":
            permitted = original.get("master_editable") is True
        elif action in {"update", "delete"} and value.get("scope") == "guests":
            permitted = calendar is None and original.get("guest_editable") is True
        elif action == "update" and calendar is None:
            # One occurrence of a series may be edited; the series itself is never touched here.
            permitted = original["editable"] or original.get("series_editable") is True
        else:
            permitted = original["editable"]
        if code != 200 or event(provider, current) != original or not permitted:
            raise ValueError(
                "Evento mudou/indisponível; nenhuma alteração enviada. Consulte novamente."
            )
        if action == "respond":
            return respond(provider, value, original, current, url, token, http, connection)
        changes = None
        if action == "update":
            all_fields = payload(provider, value["spec"])
            if value.get("scope") == "series":  # a series edit never moves times or the rule
                for key in ("start", "end"):
                    all_fields.pop(key)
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
        guests = value.get("scope") == "guests"
        before = attendee_addresses(provider, current)
        code, _ = http(
            "DELETE" if action == "delete" else "PATCH",
            # Guests are told only on the reviewed guest path; Outlook always notifies them there.
            url + (("?sendUpdates=all" if guests else "?sendUpdates=none") if provider == "google" else ""),
            token=token,
            etag=original["etag"],
            body=changes,
        )
        if code not in ({204} if action == "delete" else {200}):
            raise ValueError("Alteração recusada/não confirmada; confira calendário. Sem retry.")
    code, response = http("GET", target_base + "/" + quote(identifier, safe=""), token=token)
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
        if action == "update" and checked["recurrence"] != original["recurrence"]:
            raise ValueError("Evento enviado, mas a regra de repetição divergiu; resultado incerto.")
        if any(
            checked[key] != value["spec"][key]
            for key in ("title", "body", "location", "start", "end")
        ):
            raise ValueError("Evento enviado, mas dados relidos divergem; resultado incerto.")
        if value.get("scope") == "guests" and attendee_addresses(provider, response) != before:
            raise ValueError("Evento enviado, mas a lista de convidados relida mudou; resultado incerto.")
        if action == "invite" and attendee_addresses(provider, response) != sorted(
            address.casefold() for address in value["attendees"]
        ):
            raise ValueError("Convite enviado, mas a lista relida diverge; resultado incerto.")
    return {"connection": connection, "remote_id": identifier, "verified": True}
