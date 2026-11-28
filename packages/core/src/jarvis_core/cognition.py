"""Cognition as labelled usage indicators (Phase 11).

Integration index, operational state and reflections. What the 2.0 presented as "integrated
information" (Φ), phenomenological reports, existential reflections and emotional state becomes,
here, arithmetic over the same audit rows as the self report, with the formula shown next to every
number. Nothing here measures or claims consciousness, experience or feelings; it is computed on
request, uses no model, stores nothing and authorizes nothing.
"""

from __future__ import annotations

import math
from collections import Counter
from datetime import timedelta

from .self_report import wilson

GAP = timedelta(minutes=30)  # two actions this close count as used together
HIGH_INTEGRATION, LOW_INTEGRATION = 50, 10
DISCLAIMER = (
    "Indicadores de uso calculados por fórmulas fixas sobre os registros de ações que você "
    "aprovou. Não são "
    "Φ, não medem consciência, experiência nem sentimento, e o Jarvis não sente nada."
)
CAPABILITY_LABELS = {
    "notes": "notas",
    "tasks": "tarefas",
    "agenda": "agenda",
    "commands": "comandos da Conversa",
    "routines": "rotinas",
    "media": "mídia",
    "vision": "visão",
    "research": "pesquisa",
    "telegram": "Telegram",
    "calendars": "calendários",
    "developer": "modo Desenvolvedor",
    "plugins": "plugins",
    "meetings": "reuniões",
}


def _capability(name):
    """A readable capability name; anything unknown is reduced to safe characters (never markup)."""
    if name in CAPABILITY_LABELS:
        return CAPABILITY_LABELS[name]
    cleaned = "".join(c for c in str(name or "") if c.isalnum() or c in "_-")[:40]
    return cleaned or "outra"


def integration(done):
    """How varied and connected the use of capabilities is, 0..100, with its parts."""
    counts = Counter(key[0] for _, key, _ in done)
    n, total = len(counts), sum(counts.values())
    pairs, transitions = set(), 0
    for (first_at, first, _), (second_at, second, _) in zip(done, done[1:], strict=False):
        if second_at - first_at <= GAP and first[0] != second[0]:
            pairs.add(frozenset((first[0], second[0])))
            transitions += 1
    possible = n * (n - 1) // 2
    density = len(pairs) / possible if possible else 0.0
    entropy = -sum(c / total * math.log(c / total) for c in counts.values()) if total else 0.0
    balance = entropy / math.log(n) if n > 1 else 0.0
    index = round(100 * density * balance)
    return {
        "name": "Índice de integração",
        "value": index,
        "parts": {
            "capabilities": n,
            "pairs_used_together": len(pairs),
            "possible_pairs": possible,
            "density": round(density, 2),
            "balance": round(balance, 2),
            "transitions": transitions,
        },
        "formula": (
            "índice = 100 × densidade × equilíbrio. Densidade = pares de capacidades usadas uma "
            "logo depois da "
            f"outra (até {int(GAP.total_seconds() // 60)} min) ÷ pares possíveis (n × (n − 1) ÷ "
            "2). Equilíbrio = "
            "entropia de Shannon do uso por capacidade ÷ ln(n). Com menos de duas capacidades, o "
            "índice é 0."
        ),
        "how": (
            f"{n} capacidade(s), {len(pairs)} de {possible} par(es) usados juntos (densidade "
            f"{density:.2f}), "
            f"equilíbrio {balance:.2f}: 100 × {density:.2f} × {balance:.2f} = {index}."
        ),
        "not": "Não é o Φ da teoria da informação integrada: só descreve o seu padrão de uso.",
    }


def operational_state(done, now, zone, days, observability=None):
    """Plain facts about recent operation, each with the count it comes from."""
    lines = []
    total = len(done)
    recent = sum(1 for moment, _, _ in done if moment >= (now - timedelta(days=1)).astimezone(zone))
    daily = total / days if days else 0.0
    ratio = recent / daily if daily else 0.0
    lines.append(
        {
            "name": "Carga das últimas 24 h",
            "value": f"{recent} ação(ões)",
            "how": (
                f"{recent} nas últimas 24 h contra a média de {daily:.1f} por dia nos últimos "
                f"{days} dias (razão {ratio:.1f})."
            ),
        }
    )
    confirmed = sum(1 for _, _, outcome in done if outcome == "confirmed")
    low, high = wilson(confirmed, total)
    lines.append(
        {
            "name": "Confiabilidade",
            "value": f"{confirmed / total:.0%}" if total else "sem dados",
            "how": (
                f"{confirmed} de {total} ações confirmadas; intervalo de 95% (Wilson) entre "
                f"{low:.0%} e {high:.0%}."
                if total
                else "Nenhuma ação confirmada por você na janela."
            ),
        }
    )
    uncertain = sum(1 for _, _, outcome in done if outcome == "uncertain")
    lines.append(
        {
            "name": "Resultados incertos",
            "value": str(uncertain),
            "how": (
                "Ações cujo efeito pode ter acontecido sem confirmação; nunca são repetidas "
                "sozinhas."
            ),
        }
    )
    counts = Counter(key[0] for _, key, _ in done)
    if counts:
        top, amount = counts.most_common(1)[0]
        lines.append(
            {
                "name": "Capacidade mais usada",
                "value": _capability(top),
                "how": f"{amount} de {total} ações ({amount / total:.0%}).",
            }
        )
        hours = Counter(moment.hour for moment, _, _ in done)
        hour, at_hour = sorted(hours.items(), key=lambda item: (-item[1], item[0]))[0]
        lines.append(
            {
                "name": "Horário de pico",
                "value": f"{hour:02d}h",
                "how": (
                    f"{at_hour} ação(ões) começaram nessa hora (fuso {zone}); empate fica com a "
                    "hora mais cedo."
                ),
            }
        )
    if observability is not None:
        breakers = observability.get("breakers", {})
        lines.append(
            {
                "name": "Disjuntores abertos agora",
                "value": str(breakers.get("open", 0)),
                "how": "Da observabilidade desta sessão (só na memória).",
            }
        )
    return {"lines": lines, "ratio": round(ratio, 2), "uncertain": uncertain, "total": total}


def reflections(done, index, state):
    """Sentences picked by fixed rules from the numbers above; each one shows its rule."""
    total, uncertain = state["total"], state["uncertain"]
    failed = sum(1 for _, _, outcome in done if outcome == "failed")
    confirmed = sum(1 for _, _, outcome in done if outcome == "confirmed")
    counts = Counter(key[0] for _, key, _ in done)
    picked = []

    def add(rule, text):
        picked.append({"rule": rule, "text": text})

    if not total:
        add(
            "nenhuma ação confirmada na janela",
            "Ainda não tenho histórico neste período para dizer algo sobre o meu funcionamento.",
        )
    if uncertain:
        add(
            "resultados incertos ≥ 1",
            f"Há {uncertain} resultado(s) incerto(s). Não sei se tiveram efeito e não vou "
            "repeti-los: confira antes de pedir de novo.",
        )
    if total >= 5 and failed / total >= 0.3:
        add(
            "falhas ≥ 30% com 5 ou mais ações",
            f"{failed / total:.0%} das ações não deram certo. Vale revisar a configuração das "
            "capacidades envolvidas.",
        )
    if total >= 10 and confirmed / total >= 0.9:
        add(
            "confirmadas ≥ 90% com 10 ou mais ações",
            "As ações recentes têm dado certo de forma consistente.",
        )
    if index["value"] >= HIGH_INTEGRATION:
        add(
            f"índice de integração ≥ {HIGH_INTEGRATION}",
            "Você tem combinado várias capacidades em sequência; rotinas de comandos podem "
            "poupar passos.",
        )
    elif counts and index["value"] <= LOW_INTEGRATION:
        top = counts.most_common(1)[0][0]
        add(
            f"índice de integração ≤ {LOW_INTEGRATION}",
            f"O uso está concentrado em {_capability(top)}; o resto do Jarvis quase não aparece "
            "no período.",
        )
    if state["ratio"] >= 2:
        add(
            "carga das últimas 24 h ≥ 2 × a média",
            "Hoje o ritmo está bem acima do comum para este projeto.",
        )
    return {
        "items": picked,
        "note": (
            "Frases escolhidas por regras fixas a partir das contagens acima; não são "
            "pensamentos nem sentimentos."
        ),
    }


def report(done, now, zone, days, observability=None):
    index = integration(done)
    state = operational_state(done, now, zone, days, observability)
    return {
        "disclaimer": DISCLAIMER,
        "integration": index,
        "operational_state": state["lines"],
        "reflections": reflections(done, index, state),
    }


def conversation_text(result):
    cognition = result["cognition"]
    lines = ["Consulta local, sem executar nada. " + cognition["disclaimer"]]
    index = cognition["integration"]
    lines.append(f"{index['name']}: {index['value']} de 100. {index['how']}")
    for item in cognition["operational_state"]:
        lines.append(f"• {item['name']}: {item['value']} — {item['how']}")
    for item in cognition["reflections"]["items"]:
        lines.append(f"Reflexão (regra: {item['rule']}): {item['text']}")
    lines.append("Detalhes e fórmulas em Visão geral → Estado e autoconhecimento.")
    return "\n".join(lines)
