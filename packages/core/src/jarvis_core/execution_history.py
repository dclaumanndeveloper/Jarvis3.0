"""One read-only history of what was executed, built on request from the runtime journal.

Every effect in Jarvis 3.0 already leaves a receipt (and, when it was reviewed, an approval row)
in the project's ``runtime.sqlite3``. This module only reads those rows and turns them into a list
a person can filter: when, where it came from (Conversa, a panel or the program itself), which
action, and how it ended. It stores nothing, starts no job, calls no model and never repeats an
attempt: an ``uncertain`` row is shown so it can be checked by hand.

Text from an approved turn (what the person typed, a note's content) is never copied into the
history; only the receipt's message, written by the executor, and the program's own summary of a
scheduled effect are shown, both truncated.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone

from .usage_insights import label, safe_key, zone_of

MIN_DAYS, MAX_DAYS, DEFAULT_DAYS = 1, 90, 7
MAX_LIMIT, DEFAULT_LIMIT = 200, 100
STATES = frozenset({"all", "confirmed", "failed", "uncertain", "dispatched"})
ORIGINS = frozenset({"all", "conversation", "autonomy", "panel", "automatic"})
ORIGIN_LABELS = {
    "conversation": "Conversa",
    "autonomy": "Conversa, sozinho",
    "panel": "Painel",
    "automatic": "Automático",
}
STATE_LABELS = {
    "confirmed": "confirmada",
    "failed": "não concluída",
    "uncertain": "incerta — confira antes de repetir",
    "dispatched": "iniciada, ainda não confirmada",
}


class HistoryError(ValueError):
    """Safe, user-facing message."""


def _clean(text, limit):
    if not isinstance(text, str):
        return ""
    cleaned = "".join(" " if ord(char) < 32 or ord(char) == 127 else char for char in text)
    cleaned = " ".join(cleaned.split())
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1] + "…"


def validate(days, state, origin, include_skipped, limit):
    if type(days) is not int or not MIN_DAYS <= days <= MAX_DAYS:
        raise HistoryError(f"Escolha de {MIN_DAYS} a {MAX_DAYS} dias.")
    if state not in STATES:
        raise HistoryError("Estado inválido. Use all, confirmed, failed, uncertain ou dispatched.")
    if origin not in ORIGINS:
        raise HistoryError("Origem inválida. Use all, conversation, autonomy, panel ou automatic.")
    if type(include_skipped) is not bool:
        raise HistoryError("include_skipped deve ser verdadeiro ou falso.")
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        raise HistoryError(f"Limite de 1 a {MAX_LIMIT} registros.")


def _origin(row):
    if row.capability is None:
        return "automatic"
    if row.capability == "commands":
        # Released by the autonomy policy without a click (docs/AUTONOMY.md).
        return "autonomy" if row.evidence.get("autonomy_level") in (1, 2) else "conversation"
    return "panel"


def _action(row):
    """The action as a person would name it; a Conversa command names its inner action."""
    if row.capability is None:
        return None, None
    if row.capability == "commands":
        inner = row.evidence.get("command_capability"), row.evidence.get("command_action")
        if all(isinstance(item, str) and item.isidentifier() for item in inner):
            return inner
    return row.capability, row.action


def _local(value, zone):
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return ""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(zone).strftime("%d/%m/%Y %H:%M")


def entry(row, zone):
    capability, action = _action(row)
    origin = _origin(row)
    state = row.state if row.state in STATE_LABELS else "uncertain"
    skipped = row.evidence.get("execution_skipped") is True
    if capability is None:
        name = _clean(row.summary, 120) or "Efeito registrado pelo programa"
        key = "automatic"
    else:
        name, key = label(capability, action), safe_key(capability, action)
        name = name[:1].upper() + name[1:]
    return {
        "id": _clean(row.receipt_id, 64),
        "occurred_at": _clean(row.occurred_at, 40),
        "local_time": _local(row.occurred_at, zone),
        "origin": origin,
        "origin_label": ORIGIN_LABELS[origin],
        "action": name,
        "key": key,
        "state": state,
        "state_label": STATE_LABELS[state],
        "executed": not skipped,
        "message": _clean(row.message, 200),
    }


def report(
    rows, now, days, zone, *, state="all", origin="all", include_skipped=False, limit=DEFAULT_LIMIT
):
    """Filter journal rows (newest first) into the shared execution history; read-only."""
    validate(days, state, origin, include_skipped, limit)
    since = now - timedelta(days=days)
    entries = []
    for row in rows:
        try:
            moment = datetime.fromisoformat(row.occurred_at)
        except (TypeError, ValueError):
            continue
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        if moment < since:
            continue
        item = entry(row, zone)
        if not include_skipped and not item["executed"]:
            continue
        if origin != "all" and item["origin"] != origin:
            continue
        if state != "all" and item["state"] != state:
            continue
        entries.append(item)
    counts = Counter(item["state"] for item in entries)
    return {
        "window": {"days": days, "zone": getattr(zone, "key", "UTC"), "total": len(entries)},
        "filters": {"state": state, "origin": origin, "include_skipped": include_skipped},
        "counts": {
            name: counts.get(name, 0) for name in ("confirmed", "failed", "uncertain", "dispatched")
        },
        "entries": entries[:limit],
        "truncated": len(entries) > limit,
        "how": (
            "Lido agora do registro local de recibos e aprovações deste projeto, sem guardar "
            "nada novo. Mostra o que o Jarvis executou pela Conversa, pelos painéis e sozinho "
            "(lembretes, rotinas e serviços já autorizados). O texto que você digitou não "
            "aparece: só a ação, o estado e a mensagem do recibo. Nada aqui repete uma ação: "
            "um item incerto deve ser conferido por você."
        ),
    }


def conversation_text(result):
    """The short read-only answer for the Conversa command."""
    entries = result["entries"][:10]
    if not entries:
        return (
            "Consulta local, sem alterações: nenhuma ação executada nos últimos "
            f"{result['window']['days']} dia(s) neste projeto."
        )
    rows = [
        f"• {item['local_time']} · {item['origin_label']} · {item['action']} · "
        f"{item['state_label']}"
        for item in entries
    ]
    counts = result["counts"]
    tail = ""
    if result["window"]["total"] > len(entries):
        tail = (
            f"\nMostrando 10 de {result['window']['total']}. "
            "Veja o histórico completo em Visão geral."
        )
    return (
        "Consulta local, sem alterações. Histórico de execução dos últimos "
        f"{result['window']['days']} dia(s) "
        f"({counts['confirmed']} confirmada(s), {counts['failed']} não concluída(s), "
        f"{counts['uncertain']} incerta(s)):\n" + "\n".join(rows) + tail
    )


def zone(name):
    try:
        return zone_of(name)
    except ValueError as error:
        raise HistoryError(str(error)) from None
