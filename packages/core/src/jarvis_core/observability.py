"""Observabilidade do próprio Jarvis: estágios do turno, disjuntores e registro de eventos.

Tudo fica só na memória, com limites fixos, e é lido sob consulta. Mede durações e conta
códigos; nunca guarda texto digitado, respostas do modelo, parâmetros, caminhos, mensagens de
erro ou identificadores de notas, tarefas e conversas. Nada aqui é gravado em disco, enviado
para fora ou usado para repetir uma ação.

* **Estágios do turno**: quanto tempo cada etapa de um turno levou (receber, reconhecer o
  comando, responder, preparar a aprovação, confirmar, executar e gravar).
* **Disjuntores**: depois de falhas seguidas, um disjuntor *aplicado* pula a chamada por um
  intervalo e usa o caminho seguro que já existia (a IA local da Conversa cai no modo
  determinístico); um disjuntor *observado* só mostra o estado e nunca bloqueia nada. Nenhum
  disjuntor repete uma chamada nem troca de provedor sozinho.
* **Registro de eventos**: o próprio log do Jarvis, só com nível, origem e código (por
  exemplo ``history.invalid_history_request``), para o monitor sob consulta.
"""

from __future__ import annotations

import math
import re
import time
from collections import Counter, deque
from contextlib import contextmanager
from datetime import datetime, timezone
from threading import Lock

from .latency import percentile

STAGES = ("receive", "route", "approval", "respond", "confirm", "dispatch", "persist")
STAGE_LABELS = {
    "receive": "Receber e registrar o turno",
    "route": "Reconhecer o comando local",
    "approval": "Preparar a aprovação",
    "respond": "Gerar a resposta",
    "confirm": "Validar a confirmação",
    "dispatch": "Executar a ação",
    "persist": "Gravar o resultado",
}
PATHS = ("deterministic", "local_ai", "local_ai_context", "cloud_ai", "command", "execution")
PATH_LABELS = {
    "deterministic": "Resposta determinística",
    "local_ai": "IA local",
    "local_ai_context": "IA local com contexto revisado",
    "cloud_ai": "IA em nuvem",
    "command": "Comando local da Conversa",
    "execution": "Confirmação e execução",
}
LEVELS = ("info", "warning", "error")
MAX_TURNS = 200
MAX_BREAKERS = 32
MAX_EVENTS = 500
SHOWN_EVENTS = 20
SHOWN_CODES = 12
_SAFE = re.compile(r"[a-z][a-z0-9_]{0,47}")


def safe_code(value, fallback="other"):
    """A lowercase identifier, or ``fallback``: free text never reaches the log."""
    if not isinstance(value, str):
        return fallback
    return value if _SAFE.fullmatch(value) else fallback


def _finite(seconds):
    return (
        isinstance(seconds, (int, float))
        and not isinstance(seconds, bool)
        and math.isfinite(seconds)
        and seconds >= 0
    )


def _ms(seconds):
    return round(seconds * 1000, 1)


def _summary(values):
    ordered = sorted(values)
    return {
        "count": len(ordered),
        "mean_ms": _ms(sum(ordered) / len(ordered)),
        "p50_ms": _ms(percentile(ordered, 0.5)),
        "p95_ms": _ms(percentile(ordered, 0.95)),
        "max_ms": _ms(ordered[-1]),
    }


class StageTimer:
    """Times the stages of one turn; ``finish`` hands them to the recorder once."""

    def __init__(self, recorder, clock):
        self._recorder, self._clock = recorder, clock
        self._stages, self._done = {}, False

    @contextmanager
    def stage(self, name):
        if name not in STAGES:
            raise ValueError("Estágio de turno desconhecido.")
        started = self._clock()
        try:
            yield
        finally:
            self._stages[name] = self._stages.get(name, 0.0) + max(0.0, self._clock() - started)

    def add(self, name, seconds):
        if name in STAGES and _finite(seconds):
            self._stages[name] = self._stages.get(name, 0.0) + float(seconds)

    def finish(self, path):
        if self._done:
            return
        self._done = True
        self._recorder.record(path, self._stages)


class TurnStageRecorder:
    def __init__(self, *, maxlen=MAX_TURNS, clock=time.perf_counter):
        self._turns = deque(maxlen=maxlen)
        self._lock, self._clock, self._maxlen = Lock(), clock, maxlen
        self.since = datetime.now(timezone.utc)

    def timer(self):
        return StageTimer(self, self._clock)

    def record(self, path, stages):
        if path not in PATHS or not isinstance(stages, dict) or not stages:
            return
        clean = {
            name: float(value)
            for name, value in stages.items()
            if name in STAGES and _finite(value)
        }
        if not clean:
            return
        with self._lock:
            self._turns.append((path, clean, sum(clean.values())))

    def report(self):
        with self._lock:
            turns = list(self._turns)
        stages, paths = [], []
        for name in STAGES:
            values = [item[1][name] for item in turns if name in item[1]]
            if values:
                stages.append({"stage": name, "label": STAGE_LABELS[name], **_summary(values)})
        for name in PATHS:
            totals = [item[2] for item in turns if item[0] == name]
            if totals:
                paths.append({"path": name, "label": PATH_LABELS[name], **_summary(totals)})
        slowest = max(stages, key=lambda item: (item["p95_ms"], item["stage"]), default=None)
        return {
            "since": self.since.isoformat(),
            "turns": len(turns),
            "stages": stages,
            "paths": paths,
            "slowest_stage": slowest["stage"] if slowest else None,
            "how": (
                "Cada turno marca o início e o fim de cada etapa com o relógio do sistema. "
                f"Valem os últimos {self._maxlen} turnos desde que o Jarvis abriu; p50 é a "
                "mediana e "
                "p95 o tempo que 95% dos turnos não ultrapassaram (posição mais próxima). Só a "
                "duração "
                "é guardada, na memória, e some ao fechar o app."
            ),
        }


class CircuitBreaker:
    """Closed → open after ``threshold`` consecutive failures → half-open after ``cooldown``.

    ``allow`` only answers whether to try now; it never retries anything itself. An observed
    breaker always allows and only reports what its state would be.
    """

    CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"

    def __init__(
        self, name, *, enforced, threshold=3, cooldown=60.0, clock=time.monotonic, on_change=None
    ):
        if (
            not isinstance(threshold, int)
            or not 1 <= threshold <= 20
            or not _finite(cooldown)
            or not 1 <= cooldown <= 3600
        ):
            raise ValueError("Disjuntor fora dos limites.")
        self.name, self.enforced = safe_code(name), bool(enforced)
        self.threshold, self.cooldown = threshold, float(cooldown)
        self._clock, self._on_change, self._lock = clock, on_change, Lock()
        self.state, self.consecutive, self.opened_at, self._probing = self.CLOSED, 0, None, False
        self.successes = self.failures = self.opens = self.skipped = 0
        self.changed_at = datetime.now(timezone.utc)

    def _set(self, state):
        if state != self.state:
            self.state, self.changed_at = state, datetime.now(timezone.utc)
            if self._on_change is not None:
                self._on_change(self, state)

    def _refresh(self):
        if self.state == self.OPEN and self._clock() - self.opened_at >= self.cooldown:
            self._probing = False
            self._set(self.HALF_OPEN)

    def allow(self):
        with self._lock:
            self._refresh()
            if not self.enforced or self.state == self.CLOSED:
                return True
            if self.state == self.HALF_OPEN and not self._probing:
                self._probing = True  # exactly one trial call; its outcome decides the state
                return True
            self.skipped += 1
            return False

    def success(self):
        with self._lock:
            self.successes += 1
            self.consecutive, self._probing = 0, False
            self._set(self.CLOSED)

    def failure(self):
        with self._lock:
            self.failures += 1
            self.consecutive += 1
            self._refresh()
            if self.state == self.HALF_OPEN or (
                self.state == self.CLOSED and self.consecutive >= self.threshold
            ):
                self.opened_at, self._probing = self._clock(), False
                self.opens += 1
                self._set(self.OPEN)

    def snapshot(self):
        with self._lock:
            self._refresh()
            remaining = (
                max(0, math.ceil(self.cooldown - (self._clock() - self.opened_at)))
                if self.state == self.OPEN
                else 0
            )
            return {
                "name": self.name,
                "enforced": self.enforced,
                "state": self.state,
                "consecutive_failures": self.consecutive,
                "threshold": self.threshold,
                "cooldown_s": int(self.cooldown),
                "retry_in_s": remaining,
                "successes": self.successes,
                "failures": self.failures,
                "opens": self.opens,
                "skipped": self.skipped,
                "changed_at": self.changed_at.isoformat(),
            }


BREAKER_LABELS = {
    "local_ai_conversation": "IA local da Conversa",
}


class BreakerBoard:
    def __init__(self, *, events=None, clock=time.monotonic, max_breakers=MAX_BREAKERS):
        self._breakers, self._events, self._clock = {}, events, clock
        self._max, self._lock = max_breakers, Lock()

    def _changed(self, breaker, state):
        if self._events is not None:
            level = "warning" if state == CircuitBreaker.OPEN else "info"
            self._events.record(level, "breaker", f"{breaker.name}_{state}")

    def get(self, name, *, enforced, threshold=3, cooldown=60.0):
        key = safe_code(name)
        with self._lock:
            breaker = self._breakers.get(key)
            if breaker is None:
                if len(self._breakers) >= self._max:
                    return None
                breaker = self._breakers[key] = CircuitBreaker(
                    key,
                    enforced=enforced,
                    threshold=threshold,
                    cooldown=cooldown,
                    clock=self._clock,
                    on_change=self._changed,
                )
            return breaker

    def observe(self, name, ok):
        """Observed breaker: records the outcome, never blocks a call."""
        breaker = self.get(f"capability_{safe_code(name)}", enforced=False)
        if breaker is None:
            return
        (breaker.success if ok else breaker.failure)()

    def report(self):
        with self._lock:
            breakers = list(self._breakers.values())
        rows = []
        for breaker in breakers:
            item = breaker.snapshot()
            name = item["name"]
            item["label"] = BREAKER_LABELS.get(name) or (
                f"Capacidade {name.removeprefix('capability_')}"
                if name.startswith("capability_")
                else name
            )
            rows.append(item)
        order = {CircuitBreaker.OPEN: 0, CircuitBreaker.HALF_OPEN: 1, CircuitBreaker.CLOSED: 2}
        rows.sort(key=lambda item: (order[item["state"]], not item["enforced"], item["name"]))
        return {
            "breakers": rows,
            "open": sum(item["state"] == CircuitBreaker.OPEN for item in rows),
            "how": (
                "Um disjuntor abre depois de falhas seguidas (o limite aparece em cada linha) e "
                "fica aberto "
                "pelo intervalo mostrado; depois deixa passar uma única tentativa, que fecha o "
                "disjuntor se "
                "der certo ou o reabre se falhar. Aplicado: enquanto aberto, a IA local da "
                "Conversa não é "
                "chamada e a resposta sai do modo determinístico, como já acontecia em falhas. "
                "Observado: "
                "só mostra o estado de uma capacidade e nunca bloqueia. Nada é repetido nem "
                "trocado de "
                "provedor sozinho."
            ),
        }


class EventLog:
    """The program's own log: level, source and code only, bounded and in RAM."""

    def __init__(self, *, maxlen=MAX_EVENTS):
        self._events, self._lock, self._maxlen = deque(maxlen=maxlen), Lock(), maxlen
        self.total, self.since = 0, datetime.now(timezone.utc)

    def record(self, level, source, code):
        if level not in LEVELS:
            level = "error"
        entry = (datetime.now(timezone.utc), level, safe_code(source), safe_code(code))
        with self._lock:
            self._events.append(entry)
            self.total += 1

    def report(self, *, now=None):
        now = now or datetime.now(timezone.utc)
        with self._lock:
            events, total = list(self._events), self.total
        recent = [item for item in events if (now - item[0]).total_seconds() <= 3600]
        codes = Counter(f"{source}.{code}" for _, _, source, code in events)
        levels = Counter(level for _, level, _, _ in events)
        if levels["error"]:
            severity = "attention"
        elif levels["warning"]:
            severity = "watch"
        else:
            severity = "ok"
        return {
            "since": self.since.isoformat(),
            "total": total,
            "kept": len(events),
            "dropped": max(0, total - len(events)),
            "last_hour": len(recent),
            "severity": severity,
            "levels": {level: levels[level] for level in LEVELS},
            "top_codes": [
                {"code": code, "count": count} for code, count in codes.most_common(SHOWN_CODES)
            ],
            "recent": [
                {"at": at.isoformat(), "level": level, "source": source, "code": code}
                for at, level, source, code in reversed(events[-SHOWN_EVENTS:])
            ],
            "how": (
                f"O Jarvis anota no próprio registro, só na memória, os últimos {self._maxlen} "
                "eventos: "
                "respostas de erro da API local (pelo código, nunca pela mensagem), falhas e "
                "incertezas de "
                "execução (pela capacidade e ação), exceções internas (pelo tipo) e mudanças dos "
                "disjuntores. "
                "Nenhum texto seu, caminho, parâmetro ou conteúdo externo entra no registro."
            ),
        }


class Observability:
    """One owner for the three RAM-only views; read on request only."""

    def __init__(self, *, clock=time.perf_counter, monotonic=time.monotonic):
        self.events = EventLog()
        self.stages = TurnStageRecorder(clock=clock)
        self.breakers = BreakerBoard(events=self.events, clock=monotonic)

    def record_receipt(self, capability, action, state, exception=None):
        if exception is not None:
            self.events.record(
                "error",
                capability,
                f"{safe_code(type(exception).__name__.casefold(), 'exception')}",
            )
        elif state in {"failed", "uncertain"}:
            self.events.record(
                "error" if state == "uncertain" else "warning",
                capability,
                f"{safe_code(action)}_{state}",
            )

    def report(self, latency=None):
        result = {
            "stages": self.stages.report(),
            "breakers": self.breakers.report(),
            "events": self.events.report(),
            "note": (
                "Observabilidade do próprio Jarvis, calculada só quando você consulta. Mostra "
                "durações e "
                "contagens, nunca o conteúdo; vale para todos os projetos desta sessão e some ao "
                "fechar o app."
            ),
        }
        if latency is not None:
            result["actions"] = latency
        return result


STATE_LABELS = {"closed": "fechado", "open": "aberto", "half_open": "meio-aberto (uma tentativa)"}


def conversation_text(report):
    """Plain read-only summary for the Conversa command; no identifiers, no content."""
    stages, breakers, events = report["stages"], report["breakers"], report["events"]
    lines = [
        "Consulta local, sem executar nada. Observabilidade desta sessão (só durações e contagens):"
    ]
    if stages["turns"]:
        lines.append(f"Turnos medidos: {stages['turns']}.")
        for item in stages["stages"]:
            lines.append(
                f"• {item['label']}: p50 {item['p50_ms']} ms, p95 {item['p95_ms']} ms "
                f"({item['count']}×)"
            )
    else:
        lines.append("Nenhum turno medido ainda.")
    active = [item for item in breakers["breakers"] if item["state"] != "closed"]
    if active:
        for item in active[:6]:
            mode = "aplicado" if item["enforced"] else "só observação"
            lines.append(f"• Disjuntor {item['label']}: {STATE_LABELS[item['state']]} ({mode}).")
    else:
        lines.append(f"Disjuntores: {len(breakers['breakers'])} acompanhado(s), nenhum aberto.")
    lines.append(
        f"Registro próprio: {events['levels']['error']} erro(s), {events['levels']['warning']} "
        "aviso(s), "
        f"{events['last_hour']} evento(s) na última hora."
    )
    lines.append("Detalhes em Visão geral → Observabilidade do Jarvis.")
    return "\n".join(lines)
