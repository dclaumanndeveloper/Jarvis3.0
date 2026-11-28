"""Read-only calendar listing and incremental sync of the principal calendar (phase 15.3).

Runs inside the calendar worker. URLs are always built here from fixed hosts; from a provider
link only the opaque token value is kept (``pageToken``/``syncToken`` on Google,
``$skiptoken``/``$deltatoken`` on Outlook), never the link itself. Nothing is written remotely.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlencode, urlsplit

GOOGLE_CALENDAR_LIST = "https://www.googleapis.com/calendar/v3/users/me/calendarList"
GOOGLE_EVENTS = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
OUTLOOK_DELTA = "https://graph.microsoft.com/v1.0/me/calendarView/delta"
GOOGLE_WRITABLE_ROLES = {"writer", "owner"}
TOKEN = re.compile(r"[A-Za-z0-9_.~=+/%-]{1,4096}")
MAX_PAGES = {"google": 4, "outlook": 20}
MAX_ITEMS = 500


class SyncExpired(ValueError):
    """The provider no longer accepts the token: a full sync is needed."""


def valid_token(value):
    return isinstance(value, str) and TOKEN.fullmatch(value) is not None


def google_calendars(http, token, *, valid_id, bounded, limit):
    """The account's calendars (id, name, principal, editable), read only."""
    url = GOOGLE_CALENDAR_LIST + "?" + urlencode({"maxResults": limit, "minAccessRole": "reader"})
    code, response = http("GET", url, token=token)
    if code in {401, 403}:
        raise ValueError(
            "O Google recusou a lista de calendários. Reconecte a conta para autorizar só a "
            "leitura da lista (permissão nova nesta versão)."
        )
    if code != 200:
        raise ValueError("Lista de calendários recusada (permissão/limite); sem retry.")
    items = response.get("items")
    if not isinstance(items, list) or len(items) > limit:
        raise ValueError("Lista de calendários inválida.")
    found = []
    for item in items:
        if not isinstance(item, dict) or not valid_id("google", item.get("id")):
            raise ValueError("Calendário remoto inválido.")
        found.append(
            {
                "id": item["id"],
                "name": bounded(
                    item.get("summaryOverride") or item.get("summary") or "Sem nome", 300
                )
                or "Sem nome",
                "default": item.get("primary") is True,
                "can_edit": item.get("accessRole") in GOOGLE_WRITABLE_ROLES,
            }
        )
    return {"calendars": found, "partial": bool(response.get("nextPageToken"))}


def _token_from_link(link, name):
    if not isinstance(link, str):
        return None
    values = parse_qs(urlsplit(link).query).get(name)
    if not values or not valid_token(values[0]):
        raise ValueError("Resposta de sincronização inválida.")
    return values[0]


def sync(provider, query, sync_token, http, token, *, normalize):
    """Pages of changes since ``sync_token`` (or a full read of ``query`` without one).

    Returns ``{"changes": [{"id", "removed", "event"}], "sync_token", "full", "partial"}``.
    A partial result (page or item limit reached) carries no token, so the next call is full.
    """
    if sync_token is not None and not valid_token(sync_token):
        raise ValueError("Token de sincronização inválido.")
    full = sync_token is None
    changes, page, next_sync = [], None, None
    for _ in range(MAX_PAGES[provider]):
        if provider == "google":
            params = {"singleEvents": "true", "maxResults": 250, "showDeleted": "true"}
            if full:
                params.update(timeMin=query["start"], timeMax=query["end"])
            else:
                params["syncToken"] = sync_token
            if page:
                params["pageToken"] = page
            url = GOOGLE_EVENTS + "?" + urlencode(params)
        else:
            if page:
                params = {"$skiptoken": page}
            elif full:
                params = {"startDateTime": query["start"], "endDateTime": query["end"]}
            else:
                params = {"$deltatoken": sync_token}
            url = OUTLOOK_DELTA + "?" + urlencode(params)
        code, response = http("GET", url, token=token)
        if code == 410 or (provider == "outlook" and code == 400 and not full):
            raise SyncExpired(
                "A sincronização expirou no provedor; faça uma sincronização completa."
            )
        if code != 200:
            raise ValueError("Sincronização recusada (conta/permissão/limite); sem retry.")
        items = response.get("items" if provider == "google" else "value")
        if not isinstance(items, list) or len(changes) + len(items) > MAX_ITEMS:
            return {"changes": changes, "sync_token": None, "full": full, "partial": True}
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                raise ValueError("Item de sincronização inválido.")
            removed = (
                item.get("status") == "cancelled"
                if provider == "google"
                else "@removed" in item or item.get("isCancelled") is True
            )
            changes.append(
                {
                    "id": item["id"][:2048],
                    "removed": removed,
                    "event": None if removed else normalize(provider, item),
                }
            )
        if provider == "google":
            page = response.get("nextPageToken")
            next_sync = response.get("nextSyncToken")
            if page is not None and not valid_token(page):
                raise ValueError("Resposta de sincronização inválida.")
            if next_sync is not None and not valid_token(next_sync):
                raise ValueError("Resposta de sincronização inválida.")
        else:
            page = _token_from_link(response.get("@odata.nextLink"), "$skiptoken")
            next_sync = _token_from_link(response.get("@odata.deltaLink"), "$deltatoken")
        if not page:
            return {
                "changes": changes,
                "sync_token": next_sync,
                "full": full,
                "partial": not next_sync,
            }
    return {"changes": changes, "sync_token": None, "full": full, "partial": True}


def _key(value):
    if not isinstance(value, str):
        return ""
    return value + "T00:00:00Z" if len(value) == 10 else value


def apply(mirror, changes, query):
    """Apply changes to a RAM mirror ``{id: event}``; count what changed inside the window."""
    counts = {"added": 0, "updated": 0, "removed": 0}
    start, end = query["start"], query["end"]
    for change in changes:
        identifier = change["id"]
        if change["removed"]:
            if mirror.pop(identifier, None) is not None:
                counts["removed"] += 1
            continue
        item = change["event"]
        inside = (
            _key(item.get("start")) < end and _key(item.get("end") or item.get("start")) > start
        )
        if not inside:
            if mirror.pop(identifier, None) is not None:
                counts["removed"] += 1
            continue
        previous = mirror.get(identifier)
        if previous is None:
            counts["added"] += 1
        elif previous != item:
            counts["updated"] += 1
        mirror[identifier] = item
    return counts


def window(mirror, limit=50):
    events = sorted(mirror.values(), key=lambda item: (_key(item.get("start")), item["id"]))
    return events[:limit], len(events) > limit
