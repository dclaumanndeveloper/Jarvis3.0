"""Patterns in what you confirmed, computed on request from the local audit. Nothing else.

This is the 3.0 form of "learning": plain counting over rows the runtime already keeps (capability,
action, approval state, receipt state, time). It reads no message, note, task or file text, calls no
model, stores nothing new and starts no job. The result is text for a person to read: it never
changes a setting, schedules anything or authorizes an action. Acting on a suggestion still means
asking for it and going through the usual review and confirmation.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MIN_DAYS, MAX_DAYS, DEFAULT_DAYS = 7, 90, 30
MIN_REPEATS = 3          # an occurrence must repeat this many times to count as a pattern
SEQUENCE_GAP = timedelta(minutes=10)
FRICTION_RATE = 0.4
ABANDON_RATE = 0.5
MAX_PER_KIND = 5
LABELS = {
    "commands:apply": "um comando da conversa",
    "notes:create": "criar nota",
    "notes:delete": "excluir nota",
    "tasks:create": "criar tarefa",
    "tasks:complete": "concluir tarefa",
    "tasks:reopen": "reabrir tarefa",
    "tasks:update": "atualizar tarefa",
    "tasks:delete": "excluir tarefa",
    "agenda:apply": "alterar a agenda",
    "media:set_volume": "ajustar o volume",
    "media:set_mute": "silenciar ou reativar o som",
    "geo:refresh": "atualizar o Olho de Deus",
    "developer:edit_generate": "pedir uma edição ao modelo",
    "developer:run_tests": "rodar testes",
    "telegram:send": "enviar ao Telegram",
    "tasks:progress": "alterar o progresso de uma tarefa",
    "routines:create": "criar rotina de tarefas",
    "routines:delete": "excluir rotina de tarefas",
    "routines:schedule": "agendar rotina de tarefas",
    "productivity:inbox_resolve": "resolver item da caixa de entrada",
    "productivity:inbox_add": "adicionar item à caixa de entrada",
    "command_routines:save_routine": "salvar rotina de comandos",
    "command_routines:delete_routine": "excluir rotina de comandos",
    "command_routines:save_rule": "criar regra de sugestão",
    "command_routines:delete_rule": "excluir regra de sugestão",
}
WEEKDAY_HABIT = (
    "às segundas-feiras", "às terças-feiras", "às quartas-feiras", "às quintas-feiras",
    "às sextas-feiras", "aos sábados", "aos domingos",
)


class InsightsError(ValueError):
    """Safe, user-facing message."""


def zone_of(name):
    if not isinstance(name, str) or not 1 <= len(name) <= 64:
        raise InsightsError("Fuso horário inválido.")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise InsightsError("Fuso horário inválido.") from None


def window(days):
    if type(days) is not int or not MIN_DAYS <= days <= MAX_DAYS:
        raise InsightsError(f"Escolha de {MIN_DAYS} a {MAX_DAYS} dias.")
    return days


def label(capability, action):
    key = f"{capability}:{action}"
    return LABELS.get(key) or "".join(c for c in key if c.isalnum() or c in ":_-")[:60]


def safe_key(capability, action):
    """The raw identifiers, reduced to safe characters; a label for people is `label()`."""
    return "".join(c for c in f"{capability}:{action}" if c.isalnum() or c in ":_-")[:60]


def _when(value, zone):
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(zone)


def _up(text):
    return text[:1].upper() + text[1:]


def _times(count):
    return "1 vez" if count == 1 else f"{count} vezes"


def report(rows, now, days, zone):
    """Insights for the window ending at ``now``. ``rows`` are ActivityRow-like, oldest first."""
    start = now - timedelta(days=days)
    done, abandoned = [], Counter()
    totals = Counter()
    for row in rows:
        moment = _when(row.occurred_at, zone)
        if moment is None or moment < start.astimezone(zone) or moment > now.astimezone(zone) + timedelta(minutes=5):
            continue
        key = (row.capability, row.action)
        if row.approval_state == "consumed":
            done.append((moment, key, row.outcome))
        elif row.approval_state == "invalidated":
            abandoned[key] += 1
        totals[row.approval_state] += 1
    done.sort(key=lambda item: item[0])

    outcomes = defaultdict(Counter)
    for _, key, outcome in done:
        outcomes[key][outcome or "sem recibo"] += 1
    top = [
        {
            "label": label(*key), "key": safe_key(*key), "count": sum(counter.values()),
            "confirmed": counter["confirmed"], "dispatched": counter["dispatched"],
            "failed": counter["failed"], "uncertain": counter["uncertain"],
        }
        for key, counter in sorted(outcomes.items(), key=lambda item: (-sum(item[1].values()), item[0]))[:8]
    ]

    insights = {"friction": [], "abandoned": [], "routines": [], "sequences": []}
    for key, counter in sorted(outcomes.items()):
        total = sum(counter.values())
        bad = counter["failed"] + counter["uncertain"]
        if total >= MIN_REPEATS and bad / total >= FRICTION_RATE:
            insights["friction"].append({
                "title": f"{_up(label(*key))} deu problema em {bad} de {total} vezes",
                "detail": f"{counter['failed']} falha(s) e {counter['uncertain']} resultado(s) incerto(s) nos últimos {days} dias.",
                "suggestion": "Confira o aviso do recibo na Visão geral; um resultado incerto nunca é repetido sozinho.",
            })
    for key, count in sorted(abandoned.items()):
        total = count + sum(outcomes[key].values())
        if count >= MIN_REPEATS and count / total >= ABANDON_RATE:
            insights["abandoned"].append({
                "title": f"Você prepara {label(*key)}, mas costuma não confirmar ({count} de {total})",
                "detail": "Propostas que expiraram ou foram descartadas sem execução.",
                "suggestion": "Se a revisão está atrapalhando, vale ver se o pedido está saindo como você espera.",
            })

    by_key = defaultdict(list)
    for moment, key, _ in done:
        by_key[key].append(moment)
    for key, moments in sorted(by_key.items()):
        days_seen = {moment.date() for moment in moments}
        if len(days_seen) < MIN_REPEATS:
            continue
        best = max(
            ((hour, len({m.date() for m in moments if abs(m.hour + m.minute / 60 - hour) <= 1})) for hour in range(24)),
            key=lambda item: (item[1], -item[0]),
        )
        if best[1] >= MIN_REPEATS and best[1] / len(days_seen) >= 0.5:
            insights["routines"].append({
                "title": f"{_up(label(*key))} por volta das {best[0]:02d}h em {best[1]} dias diferentes",
                "detail": f"Em {len(days_seen)} dia(s) com esse uso nos últimos {days} dias.",
                "suggestion": f"Se quiser um lembrete, peça por exemplo: agende todo dia às {best[0]:02d}:00 ... "
                              "(é só um lembrete; o comando ainda exige a sua revisão e confirmação).",
            })
            continue
        weekdays = Counter(m.weekday() for m in moments)
        weekday, count = max(weekdays.items(), key=lambda item: (item[1], -item[0]))
        weeks = len({m.isocalendar()[:2] for m in moments if m.weekday() == weekday})
        if weeks >= MIN_REPEATS and count / len(moments) >= 0.6:
            insights["routines"].append({
                "title": f"{_up(label(*key))} costuma acontecer {WEEKDAY_HABIT[weekday]} ({weeks} semanas)",
                "detail": f"{count} de {len(moments)} usos caíram nesse dia da semana.",
                "suggestion": "Para um lembrete semanal, peça por exemplo: agende toda semana nesse dia às HH:MM ... "
                              "(só lembrete; a ação continua exigindo revisão).",
            })

    pairs = Counter()
    for (first_time, first, _), (second_time, second, _) in zip(done, done[1:], strict=False):
        if first != second and second_time - first_time <= SEQUENCE_GAP:
            pairs[(first, second)] += 1
    for (first, second), count in sorted(pairs.items(), key=lambda item: (-item[1], item[0])):
        if count >= MIN_REPEATS:
            insights["sequences"].append({
                "title": f"Depois de {label(*first)}, você costuma {label(*second)} ({_times(count)})",
                "detail": "Os dois com até 10 minutos de diferença.",
                "suggestion": "Nada é encadeado sozinho: cada ação continua tendo a sua própria revisão e confirmação.",
            })
    insights = {name: items[:MAX_PER_KIND] for name, items in insights.items()}
    return {
        "window": {
            "days": days, "from": start.isoformat(), "to": now.isoformat(), "zone": str(zone),
            "confirmed_events": len(done), "rows": sum(totals.values()),
        },
        "top": top,
        "insights": insights,
        "enough_data": len(done) >= MIN_REPEATS,
        "how": (
            "Calculado agora, a partir dos registros de aprovação e dos recibos deste projeto: só nomes de ação, "
            "estado e horário, nunca o texto das suas notas, tarefas ou conversas. Nada é guardado, nenhum modelo é usado, "
            "e as sugestões não executam nem autorizam nada."
        ),
    }
