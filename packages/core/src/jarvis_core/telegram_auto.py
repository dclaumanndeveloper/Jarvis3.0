"""Period-bound forwarding of NEW inbox items to Telegram.

One reviewed confirmation arms a grant that lives only in RAM: it is never written to the
project or to a backup and cannot outlive the process. The grant names the item kinds, a
duration of at most 24 hours and a hard cap of messages. Items that already existed when
the grant was armed are never sent. Every send is claimed before the network call, has its
own receipt and audit entry, and is never retried; any refusal or uncertainty ends the grant.
"""

import re
import time
from datetime import datetime, timedelta
from datetime import time as day_time
from threading import Lock, Thread
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .receipts import EffectState, ExecutionReceipt
from .telegram_worker import valid_text

KINDS = ("manual", "page_monitor", "task")
MAX_HOURS = 24
MAX_MESSAGES = 24
MIN_SPACING = 30.0
POLL = 15.0
SUMMARY = "Telegram automático"
BRIEFING_LATE = 1800.0
BRIEFING_LIMIT = 4096
BRIEFING_NOTE = "\n… (resumo abreviado; abra o Jarvis para ver tudo)"


def validate(hours, kinds, briefing=False):
    """Return ``(hours, kinds)`` normalised, or raise ``ValueError`` in Portuguese.

    A grant that also schedules the morning briefing may pick no inbox origin at all.
    """
    if isinstance(hours, bool) or not isinstance(hours, int) or not 1 <= hours <= MAX_HOURS:
        raise ValueError("Duração do envio automático entre 1 e 24 horas.")
    if (
        not isinstance(kinds, (list, tuple))
        or not (0 if briefing else 1) <= len(kinds) <= len(KINDS)
        or any(not isinstance(kind, str) or kind not in KINDS for kind in kinds)
        or len(set(kinds)) != len(kinds)
    ):
        raise ValueError("Escolha de uma a três origens: lembretes/manuais, páginas ou tarefas.")
    return hours, tuple(kind for kind in KINDS if kind in kinds)


def parse_briefing(at, zone):
    """``(HH:MM, IANA zone)`` for the optional briefing, ``None`` when not requested."""
    if at is None and zone is None:
        return None
    if not isinstance(at, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", at):
        raise ValueError("Horário do resumo no formato HH:MM, de 00:00 a 23:59.")
    if not isinstance(zone, str) or not 1 <= len(zone) <= 100:
        raise ValueError("Informe o fuso IANA para interpretar o horário do resumo.")
    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ValueError("Fuso IANA inválido para o horário do resumo.") from None
    return at, zone


def next_due(at, zone, now):
    """The first ``HH:MM`` wall-clock instant strictly after ``now`` in ``zone``."""
    tz, hour, minute = ZoneInfo(zone), int(at[:2]), int(at[3:])
    today = datetime.fromtimestamp(now, tz).date()
    for days in (0, 1):
        candidate = datetime.combine(today + timedelta(days=days), day_time(hour, minute), tzinfo=tz)
        if candidate.timestamp() > now:
            return candidate.timestamp()
    raise ValueError("Horário do resumo inválido.")


class TelegramAuto:
    """RAM-only grant plus a bounded sender thread; ``tick`` runs on the serial API loop."""

    def __init__(self, inbox, send, *, clock=time.time, poll=POLL, spacing=MIN_SPACING):
        self._inbox, self._send, self._clock = inbox, send, clock
        self._poll, self._spacing = poll, spacing
        self._lock = Lock()
        self._grant = None
        self._receipts = []
        self._thread = None
        self._closed = False
        self._generation = 0
        self._last_poll = self._last_send = 0.0
        self._state = "idle"

    @property
    def busy(self):
        thread = self._thread
        return thread is not None and thread.is_alive()

    def status(self):
        with self._lock:
            grant = self._grant
            return {
                "state": self._state,
                "armed": grant is not None,
                "until": grant["until"] if grant else 0,
                "remaining": grant["remaining"] if grant else 0,
                "sent": grant["sent"] if grant else 0,
                "kinds": list(grant["kinds"]) if grant else [],
                "briefing": (
                    {"due": grant["briefing"]["due"], "state": grant["briefing"]["state"]}
                    if grant and grant["briefing"]
                    else None
                ),
            }

    def _items(self):
        items = self._inbox.snapshot()["items"]
        if not isinstance(items, list):
            raise ValueError("Caixa de entrada inválida.")
        for item in items:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("id"), str)
                or not isinstance(item.get("kind"), str)
            ):
                raise ValueError("Item da caixa inválido.")
        return items

    def _note(self, state, message, **evidence):
        # Only a confirmed receipt may claim verification; a failed one must not.
        if state is EffectState.CONFIRMED:
            evidence["state_verified"] = True
        self._receipts.append((SUMMARY, ExecutionReceipt(state, message, evidence)))

    def arm(self, hours, kinds, briefing=None):
        """Start a grant; items already in the inbox become the never-sent baseline.

        ``briefing`` is ``(HH:MM, zone)``: the day summary is then sent once, at the next
        such instant, which must fall inside the granted period.
        """
        hours, kinds = validate(hours, kinds, briefing=briefing is not None)
        if briefing is not None:
            briefing = parse_briefing(*briefing)
        with self._lock:
            if self._closed:
                raise ValueError("Envio automático indisponível.")
            if self.busy:
                raise ValueError("Há um envio em andamento; aguarde alguns segundos.")
            baseline = {item["id"] for item in self._items()}
            now = self._clock()
            due = None
            if briefing is not None:
                due = next_due(briefing[0], briefing[1], now)
                if due > now + hours * 3600:
                    raise ValueError(
                        "O horário do resumo cai depois do fim do período autorizado; "
                        "aumente a duração."
                    )
            self._generation += 1
            self._grant = {
                "until": now + hours * 3600,
                "kinds": kinds,
                "remaining": MAX_MESSAGES,
                "sent": 0,
                "errors": 0,
                "baseline": baseline,
                "claimed": set(),
                "briefing": None
                if briefing is None
                else {"at": briefing[0], "zone": briefing[1], "due": due, "state": "pending"},
            }
            self._last_poll = self._last_send = 0.0
            self._state = "armed"
            return {
                "until": self._grant["until"],
                "hours": hours,
                "kinds": list(kinds),
                "briefing": None if briefing is None else {"at": briefing[0], "zone": briefing[1]},
            }

    def _end(self, state, reason, receipt_state=EffectState.CONFIRMED):
        grant, self._grant = self._grant, None
        self._generation += 1
        self._state = state
        if grant is not None:
            self._note(
                receipt_state,
                f"Envio automático encerrado: {reason}. {grant['sent']} mensagem(ns) enviada(s).",
                kind="auto_end",
                sent=grant["sent"],
            )

    def stop(self, reason="parada solicitada"):
        """Removing permission needs no confirmation; an in-flight send still finishes."""
        with self._lock:
            if self._grant is not None:  # nothing to revoke: keep the state as it was
                self._end("stopped", reason)

    def close(self):
        with self._lock:
            self._closed = True
            self._grant = None
            self._generation += 1

    def _briefing_text(self):
        """The day summary, cut at a whole line with a visible note if it is too long."""
        digest = self._inbox.snapshot()["digest"]
        if not isinstance(digest, str) or not digest.strip() or "\0" in digest:
            raise ValueError("Resumo do dia indisponível.")
        digest = digest.strip()
        if len(digest) <= BRIEFING_LIMIT:
            return digest
        room = BRIEFING_LIMIT - len(BRIEFING_NOTE)
        return (digest[:room].rsplit("\n", 1)[0] or digest[:room]) + BRIEFING_NOTE

    def _finish_briefing_only(self, grant):
        if not grant["kinds"] and grant["briefing"]["state"] in {"sent", "missed"}:
            self._end("completed", "resumo matinal concluído")

    @staticmethod
    def _text(item):
        title = str(item.get("title", "")).strip()
        body = str(item.get("body", "")).strip()
        text = f"{title}\n{body}" if title and body else title or body
        return text if valid_text(text) else None

    def tick(self):
        with self._lock:
            grant = self._grant
            if grant is None or self._closed or self.busy:
                return
            now = self._clock()
            if now >= grant["until"]:
                self._end("expired", "período concluído")
                return
            if now - self._last_poll < self._poll:
                return
            self._last_poll = now
            if grant["remaining"] < 1:
                self._end("exhausted", f"limite de {MAX_MESSAGES} mensagens atingido")
                return
            if now - self._last_send < self._spacing:
                return
            briefing = grant["briefing"]
            if briefing is not None and briefing["state"] == "pending" and now >= briefing["due"]:
                if now - briefing["due"] > BRIEFING_LATE:
                    briefing["state"] = "missed"
                    self._note(
                        EffectState.FAILED,
                        "Resumo matinal perdido: o Jarvis não estava rodando no horário e o atraso "
                        "passou de 30 minutos. Nada foi enviado.",
                        kind="auto_briefing",
                        execution_skipped=True,
                    )
                    self._finish_briefing_only(grant)
                    return
                try:
                    text = self._briefing_text()
                except (OSError, ValueError, TypeError, KeyError, RecursionError):
                    grant["errors"] += 1
                    if grant["errors"] >= 3:
                        self._end("stopped", "leitura do resumo do dia falhou", EffectState.FAILED)
                    return
                grant["errors"] = 0
                briefing["state"] = "sending"  # claim before any network call
                grant["remaining"] -= 1
                self._last_send = now
                self._thread = Thread(
                    target=self._work,
                    args=(self._generation, text, "briefing"),
                    daemon=True,
                    name="jarvis-telegram-auto",
                )
                self._thread.start()
                return
            if not grant["kinds"]:
                return  # briefing-only grant: nothing else to read from the inbox
            try:
                items = self._items()
            except (OSError, ValueError, TypeError, KeyError, RecursionError):
                grant["errors"] += 1
                if grant["errors"] >= 3:
                    self._end(
                        "stopped",
                        "leitura da caixa de entrada falhou",
                        EffectState.FAILED,
                    )
                return
            grant["errors"] = 0
            for item in items:
                if (
                    item["id"] in grant["baseline"]
                    or item["id"] in grant["claimed"]
                    or item["kind"] not in grant["kinds"]
                    or item.get("visible") is not True
                ):
                    continue
                grant["claimed"].add(item["id"])  # claim before any network call
                text = self._text(item)
                if text is None:
                    continue
                grant["remaining"] -= 1
                self._last_send = now
                self._thread = Thread(
                    target=self._work,
                    args=(self._generation, text),
                    daemon=True,
                    name="jarvis-telegram-auto",
                )
                self._thread.start()
                return

    def _work(self, generation, text, kind="item"):
        outcome, detail = EffectState.CONFIRMED, None
        try:
            result = self._send(text)
            identifier = result.get("message_id") if isinstance(result, dict) else None
            if type(identifier) is not int or identifier <= 0:
                raise ValueError("recibo")
            detail = identifier
        except Exception as error:  # noqa: BLE001 - nothing native may reach the audit trail
            applied = getattr(error, "applied", True)
            outcome = EffectState.FAILED if applied is False else EffectState.UNCERTAIN
        with self._lock:
            current = generation == self._generation and self._grant is not None
            if outcome is EffectState.CONFIRMED:
                if current:
                    self._grant["sent"] += 1
                    if kind == "briefing":
                        self._grant["briefing"]["state"] = "sent"
                self._note(
                    EffectState.CONFIRMED,
                    "Resumo matinal enviado ao chat configurado."
                    if kind == "briefing"
                    else "Pendência nova enviada ao chat configurado.",
                    kind="auto_briefing" if kind == "briefing" else "auto_send",
                    message_id=detail,
                )
                if current and kind == "briefing":
                    self._finish_briefing_only(self._grant)
                return
            if outcome is EffectState.FAILED:
                self._note(
                    outcome,
                    "Envio automático recusado; nada foi enviado. Sem nova tentativa.",
                    kind="auto_briefing" if kind == "briefing" else "auto_send",
                    execution_skipped=True,
                )
            else:
                self._note(
                    outcome,
                    "Envio automático interrompido; a mensagem pode ter sido entregue. "
                    "Confira o chat. Sem nova tentativa.",
                    kind="auto_briefing" if kind == "briefing" else "auto_send",
                )
            if current:
                state = "stopped" if outcome is EffectState.FAILED else "uncertain"
                self._end(state, "falha no envio")

    def drain_audit(self, record):
        with self._lock:
            receipts, self._receipts = self._receipts, []
        for summary, receipt in receipts:
            record(summary, receipt)
