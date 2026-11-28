"""What the assistant can say about itself, worked out on request from the same audit rows as the usage patterns.

Three read-only views, each with the arithmetic shown:
- a *functional state*: an indicator of how recent actions went (successes, failures, uncertain results,
  new kinds of action), with decay. It is a gauge of operation, not a feeling: nothing here is experienced;
- *self-knowledge*: how reliable each kind of action has been, with an honest interval and a fixed list of
  known limits;
- a *reflection*: a plain statement of what this program is, built from counts.

Like the usage patterns it reads no text, calls no model, stores nothing and authorizes nothing.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import timedelta

from .usage_insights import InsightsError, _when, label, safe_key, window, zone_of  # noqa: F401

DECAY = 0.08
THRESHOLD = 0.6      # a state only shapes the tone hint above this level
SHOWN = 0.1
MIN_SAMPLE = 5       # fewer attempts than this is "too early to say"
GOOD, BAD = 0.7, 0.5  # lower bound to call it reliable, upper bound to call it a problem
STATES = ("curiosidade", "satisfação", "frustração", "entusiasmo", "preocupação")
STATE_RULE = {
    "curiosidade": "+0,20 na primeira vez que um tipo de ação aparece",
    "satisfação": "+0,15 a cada ação confirmada",
    "frustração": "+0,25 a cada ação que falhou",
    "entusiasmo": "+0,20 a cada sucesso a partir do terceiro seguido",
    "preocupação": "+0,25 a cada resultado incerto",
}
STATE_WHY = {
    "curiosidade": "tipos de ação que apareceram pela primeira vez na janela",
    "satisfação": "ações confirmadas com resultado verificado",
    "frustração": "ações que falharam",
    "entusiasmo": "sequências de três ou mais sucessos seguidos",
    "preocupação": "resultados incertos (o efeito pode ter ocorrido sem confirmação)",
}
HINTS = {
    "frustração": "Houve falhas repetidas nas ações recentes: seja direto, reconheça a dificuldade sem se desculpar em excesso e ofereça uma alternativa concreta.",
    "preocupação": "Houve resultados incertos recentes: se for relevante, avise que alguns efeitos não puderam ser confirmados.",
    "entusiasmo": "As últimas ações deram certo em sequência: um tom um pouco mais animado é adequado.",
}
KNOWN_LIMITS = (
    "Não valido sozinho se uma ação deu certo fora do que o recibo comprova; um resultado incerto nunca é repetido.",
    "Não tenho memória entre conversas além do que está salvo no projeto e do que você revisa e envia.",
    "Modelos e provedores reais, o Windows e o hardware só foram validados onde o inventário diz.",
    "Não entendo sozinho o que uma página, arquivo ou resposta de modelo 'quer': para mim isso é dado, não ordem.",
    "Não decido nem executo ações por conta própria: tudo com efeito passa pela sua confirmação.",
    "Não sinto nada: o estado funcional abaixo é um indicador de como as ações recentes foram.",
)
STATEMENT = (
    "Sou um programa que roda neste computador. Não tenho experiências, sentimentos nem consciência; o que "
    "mostro aqui são contas sobre os registros de ações que você aprovou, feitas só quando você pede."
)


def wilson(successes, total, z=1.96):
    """95% Wilson score interval for a success rate; (0, 1) when there is no data."""
    if total <= 0:
        return 0.0, 1.0
    p = successes / total
    denominator = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denominator
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return max(0.0, min(p, centre - margin)), min(1.0, max(p, centre + margin))


def _functional_state(done):
    levels = dict.fromkeys(STATES, 0.0)
    counts = Counter()
    seen, streak = set(), 0
    for _, key, outcome in done:
        for name in STATES:
            levels[name] = max(0.0, levels[name] - DECAY)
        if key not in seen:
            seen.add(key)
            levels["curiosidade"] = min(1.0, levels["curiosidade"] + 0.2 + DECAY)
            counts["curiosidade"] += 1
        if outcome == "confirmed":
            levels["satisfação"] = min(1.0, levels["satisfação"] + 0.15 + DECAY)
            counts["satisfação"] += 1
            streak += 1
            if streak >= 3:
                levels["entusiasmo"] = min(1.0, levels["entusiasmo"] + 0.2 + DECAY)
                counts["entusiasmo"] += 1
        else:
            streak = 0
            if outcome == "failed":
                levels["frustração"] = min(1.0, levels["frustração"] + 0.25 + DECAY)
                counts["frustração"] += 1
            elif outcome == "uncertain":
                levels["preocupação"] = min(1.0, levels["preocupação"] + 0.25 + DECAY)
                counts["preocupação"] += 1
    shown = [
        {
            "name": name, "level": round(levels[name], 2), "why": f"{counts[name]} ocorrência(s): {STATE_WHY[name]}.",
            "formula": (
                f"Começa em 0; cada ação recente tira {DECAY:.2f} de todos os indicadores e {STATE_RULE[name]} "
                "(teto 1,00). Recalculado do zero a cada consulta, nunca guardado."
            ),
        }
        for name in sorted(STATES, key=lambda item: (-levels[item], item)) if levels[name] > SHOWN
    ]
    hint = ""
    for name in ("frustração", "preocupação", "entusiasmo"):
        if levels[name] >= THRESHOLD:
            hint = HINTS[name]
            break
    return {"states": shown, "dominant": shown[0]["name"] if shown else "neutro", "tone_hint": hint}


def report(rows, now, days, zone, observability=None):
    start = now - timedelta(days=days)
    done = []
    for row in rows:
        moment = _when(row.occurred_at, zone)
        if moment is None or moment < start.astimezone(zone) or moment > now.astimezone(zone) + timedelta(minutes=5):
            continue
        if row.approval_state == "consumed":
            done.append((moment, (row.capability, row.action), row.outcome))
    done.sort(key=lambda item: item[0])

    results = defaultdict(Counter)
    for _, key, outcome in done:
        results[key][outcome or "sem recibo"] += 1
    knowledge = []
    for key, counter in sorted(results.items(), key=lambda item: (-sum(item[1].values()), item[0]))[:10]:
        total = sum(counter.values())
        low, high = wilson(counter["confirmed"], total)
        if total < MIN_SAMPLE:
            verdict = "ainda cedo para dizer"
        elif low >= GOOD:
            verdict = "costuma dar certo"
        elif high < BAD:
            verdict = "costuma dar problema"
        else:
            verdict = "resultado misto"
        knowledge.append({
            "label": label(*key), "key": safe_key(*key), "attempts": total, "confirmed": counter["confirmed"],
            "interval": [round(low, 2), round(high, 2)], "verdict": verdict,
            "how": f"{counter['confirmed']} de {total} confirmadas; com esse volume a taxa real está entre {low:.0%} e {high:.0%}.",
        })
    days_active = len({moment.date() for moment, _, _ in done})
    reflection = [
        STATEMENT,
        (
            f"Nos últimos {days} dias vejo {len(done)} ação(ões) confirmada(s) por você, em {days_active} dia(s) diferentes; "
            "é só isso que sei do meu próprio funcionamento aqui."
            if done else
            f"Nos últimos {days} dias não vejo nenhuma ação confirmada por você; ainda não tenho o que dizer sobre o meu funcionamento aqui."
        ),
    ]
    weak = [item for item in knowledge if item["verdict"] == "ainda cedo para dizer"]
    if weak:
        reflection.append(
            "Tenho pouca experiência com " + ", ".join(item["label"] for item in weak[:3]) + ": prefira conferir o resultado dessas ações."
        )
    state = _functional_state(done)
    from . import cognition

    return {
        "cognition": cognition.report(done, now, zone, days, observability),
        "window": {"days": days, "from": start.isoformat(), "to": now.isoformat(), "zone": str(zone), "confirmed_events": len(done)},
        "statement": STATEMENT,
        "functional_state": {
            **state,
            "note": "Indicador de como as ações recentes foram, calculado com decaimento a cada ação; não é um sentimento.",
        },
        "self_knowledge": {"actions": knowledge, "limits": list(KNOWN_LIMITS)},
        "reflection": reflection,
        "how": (
            "Calculado agora, a partir dos registros de aprovação e dos recibos deste projeto: só nomes de ação, estado e "
            "horário, nunca o texto das suas notas, tarefas ou conversas. Nada é guardado, nenhum modelo é usado, e nada "
            "disto executa, agenda ou autoriza ações."
        ),
    }
