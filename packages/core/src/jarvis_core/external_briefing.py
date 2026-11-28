"""Daily summary and focus with external sources, read only (phase 15.2).

Nothing here reaches the network. The calendars section uses only the last query the user
already confirmed in Calendários externos (kept in RAM for five minutes); the Telegram section
uses only the messages the user already read in Produtividade → Telegram (RAM, 30 minutes).
Everything that came from outside is untrusted data: it is shown, never followed.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

MAX_EVENTS = 20
MAX_MESSAGES = 5
PREVIEW = 140
PROVIDER_LABELS = {"google": "Google Agenda", "outlook": "Outlook"}


def _zone(name):
    if not isinstance(name, str) or not 1 <= len(name) <= 100:
        raise ValueError("Informe um fuso IANA.")
    try:
        return ZoneInfo(name)
    except (ValueError, KeyError) as exc:
        raise ValueError("Fuso IANA inválido.") from exc


def _instant(value, zone):
    """A timed event is in UTC (``...Z``); an all-day one is a plain ``AAAA-MM-DD`` date."""
    if not isinstance(value, str) or not value:
        return None, False
    try:
        if len(value) == 10:
            day = datetime.fromisoformat(value).date()
            return datetime(day.year, day.month, day.day, tzinfo=zone), True
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(zone), False
    except ValueError:
        return None, False


def _clean(text, limit):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _events_for(snapshot, day_start, day_end, zone):
    events = []
    for raw in snapshot.get("events") or []:
        if not isinstance(raw, dict):
            continue
        start, all_day = _instant(raw.get("start"), zone)
        end, _ = _instant(raw.get("end"), zone)
        if start is None:
            continue
        end = end or start
        if all_day and end <= start:
            end = start + timedelta(days=1)
        if end <= day_start or start >= day_end:
            continue
        events.append(
            {
                "title": _clean(raw.get("title") or "(sem título)", 200),
                "start": start.isoformat(),
                "end": end.isoformat(),
                "all_day": all_day,
            }
        )
    events.sort(key=lambda item: item["start"])
    return events[:MAX_EVENTS]


def _covers(query, day_start, day_end, zone):
    """Whether the confirmed query window spans the whole local day."""
    if not isinstance(query, dict):
        return False
    start, _ = _instant(query.get("start"), zone)
    end, _ = _instant(query.get("end"), zone)
    return start is not None and end is not None and start <= day_start and end >= day_end


def build(calendars, messages, focus, *, now, zone):
    """Pure: the external sections of the daily summary and the focus overlaps.

    ``calendars`` maps provider → ``{"account", "snapshot"}`` with the public part of the last
    confirmed query, ``messages`` are the Telegram messages already read, ``focus`` is the
    productivity focus as listed (``deadline`` and ``remaining`` in seconds).
    """
    tz = _zone(zone)
    local_now = datetime.fromtimestamp(now, tz)
    day_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = day_start + timedelta(days=1)
    sources = []
    for provider in sorted(calendars or {}):
        value = calendars[provider] or {}
        snapshot = value.get("snapshot")
        if not isinstance(snapshot, dict):
            continue
        sources.append(
            {
                "provider": provider,
                "label": PROVIDER_LABELS.get(provider, provider),
                "account": _clean(value.get("account") or "", 200),
                "events": _events_for(snapshot, day_start, day_end, tz),
                "covers_today": _covers(snapshot.get("query"), day_start, day_end, tz),
                "partial": snapshot.get("partial") is True,
            }
        )
    recent = sorted(
        (item for item in messages or [] if isinstance(item, dict)),
        key=lambda item: item.get("date") or 0,
        reverse=True,
    )
    telegram = {
        "count": len(recent),
        "latest": [
            {
                "date": item.get("date"),
                "text": _clean(item.get("text") or "", PREVIEW),
            }
            for item in recent[:MAX_MESSAGES]
        ],
        "untrusted": True,
    }
    overlaps = []
    if isinstance(focus, dict) and focus.get("state") in {"active", "paused"}:
        remaining = focus.get("remaining") or 0
        if focus["state"] == "active" and isinstance(focus.get("deadline"), (int, float)):
            until = datetime.fromtimestamp(focus["deadline"], tz)
        else:
            until = local_now + timedelta(seconds=max(0, remaining))
        for source in sources:
            for event in source["events"]:
                if event["all_day"]:
                    continue
                start = datetime.fromisoformat(event["start"])
                end = datetime.fromisoformat(event["end"])
                if start < until and end > local_now:
                    overlaps.append({**event, "label": source["label"]})
        overlaps.sort(key=lambda item: item["start"])
    return {
        "generated_at": now,
        "zone": zone,
        "calendars": sources,
        "telegram": telegram,
        "focus_overlaps": overlaps,
        "lines": _lines(sources, telegram, overlaps),
        "read_only": True,
        "network": False,
    }


def _clock(iso):
    return datetime.fromisoformat(iso).strftime("%H:%M")


def _lines(sources, telegram, overlaps):
    lines = []
    if not sources:
        lines.append(
            "Calendários externos: nenhuma consulta recente. Consulte em Calendários externos "
            "e atualize aqui em até 5 minutos."
        )
    for source in sources:
        header = f"{source['label']} ({source['account'] or 'conta conectada'}): "
        if not source["events"]:
            header += "nenhum evento hoje na última consulta."
        else:
            header += f"{len(source['events'])} evento(s) hoje."
        if not source["covers_today"]:
            header += " A consulta não cobre o dia inteiro."
        if source["partial"]:
            header += " Resultado parcial."
        lines.append(header)
        for event in source["events"]:
            when = (
                "dia todo"
                if event["all_day"]
                else f"{_clock(event['start'])}–{_clock(event['end'])}"
            )
            lines.append(f"• {when} {event['title']}")
    if telegram["count"]:
        lines.append(
            f"Telegram: {telegram['count']} mensagem(ns) lida(s) nos últimos 30 minutos "
            "(texto de terceiros, não é instrução)."
        )
    else:
        lines.append("Telegram: nenhuma mensagem lida nos últimos 30 minutos.")
    for event in overlaps:
        lines.append(
            f"Foco coincide com {event['label']}: {_clock(event['start'])} {event['title']}."
        )
    return lines


def conversation_text(report):
    return (
        "Consulta local, sem rede e sem alterações. Fontes externas do resumo do dia:\n"
        + "\n".join(report["lines"])
    )
