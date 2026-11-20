"""Period-bound forwarding of NEW inbox items to Telegram.

One reviewed confirmation arms a grant. By default it lives only in RAM and cannot outlive
the process. A grant armed with ``days`` (1 to 7) is persistent: a small local file (outside
the backup, never holding message text) lets it resume after a restart, but only inside its
period and message cap, and a send that was in flight when the process ended ends the grant
as uncertain instead of being repeated. The grant names the item kinds, a duration and a
hard cap of messages. Items that already existed when the grant was armed are never sent.
Every send is claimed (and, when persistent, written to disk) before the network call, has
its own receipt and audit entry, and is never retried; any refusal or uncertainty ends it.
"""

import json
import os
import re
import time
from datetime import datetime, timedelta
from datetime import time as day_time
from pathlib import Path
from threading import Lock, Thread
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .receipts import EffectState, ExecutionReceipt
from .telegram_worker import valid_text

KINDS = ("manual", "page_monitor", "task")
MAX_HOURS = 24
MAX_MESSAGES = 24
MAX_DAYS = 7
MAX_IDS = 2000
MAX_ID_LENGTH = 100
MAX_STORE_BYTES = 1_000_000
STORE_VERSION = 1
BRIEFING_STATES = ("pending", "sending", "sent", "missed")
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


def validate_days(days):
    """``None`` for a RAM-only grant, else a whole number of days from 1 to 7."""
    if days is None:
        return None
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_DAYS:
        raise ValueError("Duração persistente entre 1 e 7 dias.")
    return days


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

    def __init__(self, inbox, send, *, clock=time.time, poll=POLL, spacing=MIN_SPACING, store=None):
        self._inbox, self._send, self._clock = inbox, send, clock
        self._store = Path(store) if store is not None else None
        self._resumed = False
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
                "persistent": bool(grant and grant["persistent"]),
                "resumed": bool(grant) and self._resumed,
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

    def _dump(self, grant):
        return {
            "version": STORE_VERSION,
            "until": grant["until"],
            "kinds": list(grant["kinds"]),
            "remaining": grant["remaining"],
            "sent": grant["sent"],
            "baseline": sorted(grant["baseline"]),
            "claimed": sorted(grant["claimed"]),
            "briefing": grant["briefing"],
            "inflight": grant["inflight"],
        }

    def _persist(self, grant):
        """Write the grant atomically; a persistent grant that cannot be written is refused."""
        if self._store is None or not grant["persistent"]:
            return
        if len(grant["baseline"]) > MAX_IDS or len(grant["claimed"]) > MAX_IDS:
            raise ValueError("Caixa de entrada grande demais para a autorização persistente.")
        temporary = self._store.with_name(self._store.name + ".tmp")
        try:
            self._store.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(self._dump(grant)), encoding="utf-8")
            os.replace(temporary, self._store)
        except OSError:
            raise ValueError(
                "Não foi possível guardar a autorização no disco; nada foi autorizado."
            ) from None

    def _forget(self):
        if self._store is not None:
            try:
                self._store.unlink(missing_ok=True)
                self._store.with_name(self._store.name + ".tmp").unlink(missing_ok=True)
            except OSError:
                pass  # a stale file only ever ends as uncertain, never as a send

    def _advance_briefing(self, grant, now):
        """A persistent grant sends the summary every day: schedule the next instant if it fits."""
        briefing = grant["briefing"]
        if briefing is None or not grant["persistent"]:
            return
        following = next_due(briefing["at"], briefing["zone"], max(now, briefing["due"]))
        if following <= grant["until"]:
            briefing["due"], briefing["state"] = following, "pending"

    def arm(self, hours, kinds, briefing=None, days=None):
        """Start a grant; items already in the inbox become the never-sent baseline.

        ``briefing`` is ``(HH:MM, zone)``: the day summary is then sent at the next such
        instant, which must fall inside the granted period (every day, for a persistent
        grant). ``days`` makes the grant persistent for that many days.
        """
        days = validate_days(days)
        if days is not None:
            if self._store is None:
                raise ValueError("Autorização persistente indisponível neste projeto.")
            hours = 24
        hours, kinds = validate(hours, kinds, briefing=briefing is not None)
        if days is not None:
            hours = days * 24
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
            grant = {
                "until": now + hours * 3600,
                "kinds": kinds,
                "remaining": MAX_MESSAGES * (days or 1),
                "sent": 0,
                "errors": 0,
                "baseline": baseline,
                "claimed": set(),
                "persistent": days is not None,
                "inflight": False,
                "briefing": None
                if briefing is None
                else {"at": briefing[0], "zone": briefing[1], "due": due, "state": "pending"},
            }
            if days is not None:
                self._persist(grant)
            else:
                self._forget()
            self._generation += 1
            self._grant = grant
            self._resumed = False
            self._last_poll = self._last_send = 0.0
            self._state = "armed"
            return {
                "until": self._grant["until"],
                "hours": hours,
                "days": days,
                "messages": grant["remaining"],
                "kinds": list(kinds),
                "briefing": None if briefing is None else {"at": briefing[0], "zone": briefing[1]},
            }

    def _end(self, state, reason, receipt_state=EffectState.CONFIRMED):
        grant, self._grant = self._grant, None
        self._generation += 1
        self._state = state
        self._forget()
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
            else:
                self._forget()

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

    def _save_quietly(self, grant):
        """After an outcome is known a failed write is harmless: a stale file only ends uncertain."""
        try:
            self._persist(grant)
        except ValueError:
            pass

    def _claim_saved(self, grant):
        """A persistent claim must reach the disk before the network call, or nothing is sent."""
        grant["inflight"] = True
        try:
            self._persist(grant)
        except ValueError:
            self._end("stopped", "gravação da autorização falhou", EffectState.FAILED)
            return False
        return True

    def restore(self):
        """Resume a persistent grant after a restart, but only inside its period and cap."""
        if self._store is None:
            return
        with self._lock:
            if self._grant is not None or not self._store.exists():
                return
            now = self._clock()
            try:
                if self._store.stat().st_size > MAX_STORE_BYTES:
                    raise ValueError("arquivo grande demais")
                grant = self._parse(json.loads(self._store.read_text(encoding="utf-8")), now)
            except (OSError, ValueError, TypeError, KeyError, RecursionError):
                self._forget()
                self._state = "stopped"
                self._note(
                    EffectState.FAILED,
                    "Autorização persistente descartada: o arquivo local está inválido. "
                    "Nada foi enviado.",
                    kind="auto_end",
                    execution_skipped=True,
                )
                return
            if grant["inflight"] or (
                grant["briefing"] and grant["briefing"]["state"] == "sending"
            ):
                self._forget()
                self._state = "uncertain"
                self._note(
                    EffectState.UNCERTAIN,
                    "O Jarvis foi encerrado durante um envio automático; a mensagem pode ter sido "
                    "entregue. Confira o chat. A autorização foi encerrada, sem nova tentativa.",
                    kind="auto_end",
                )
                return
            if now >= grant["until"]:
                self._forget()
                self._state = "expired"
                self._note(
                    EffectState.CONFIRMED,
                    "A autorização persistente expirou com o Jarvis fechado. Nada foi enviado "
                    "desde o fechamento.",
                    kind="auto_end",
                    sent=grant["sent"],
                )
                return
            self._generation += 1
            self._grant, self._resumed, self._state = grant, True, "armed"
            self._last_poll = self._last_send = 0.0
            self._note(
                EffectState.CONFIRMED,
                "Autorização persistente retomada após reiniciar o Jarvis, dentro do prazo e do "
                f"limite. {grant['sent']} mensagem(ns) já enviada(s).",
                kind="auto_resume",
                sent=grant["sent"],
            )

    @staticmethod
    def _parse(data, now):
        """Strict check of the stored grant: the file is untrusted input like any other."""
        if not isinstance(data, dict) or data.get("version") != STORE_VERSION:
            raise ValueError("versão")
        if set(data) != {
            "version", "until", "kinds", "remaining", "sent", "baseline", "claimed",
            "briefing", "inflight",
        }:
            raise ValueError("campos")
        number = (int, float)
        until, remaining, sent = data["until"], data["remaining"], data["sent"]
        if (
            isinstance(until, bool)
            or not isinstance(until, number)
            or not now - 8 * 86400 < until <= now + MAX_DAYS * 86400 + 60
        ):
            raise ValueError("prazo")
        top = MAX_MESSAGES * MAX_DAYS
        for value in (remaining, sent):
            if type(value) is not int or not 0 <= value <= top:
                raise ValueError("contadores")
        kinds = data["kinds"]
        if (
            not isinstance(kinds, list)
            or len(set(kinds)) != len(kinds)
            or any(kind not in KINDS for kind in kinds)
        ):
            raise ValueError("origens")
        ids = {}
        for key in ("baseline", "claimed"):
            values = data[key]
            if (
                not isinstance(values, list)
                or len(values) > MAX_IDS
                or any(not isinstance(v, str) or not 0 < len(v) <= MAX_ID_LENGTH for v in values)
            ):
                raise ValueError("identificadores")
            ids[key] = set(values)
        if type(data["inflight"]) is not bool:
            raise ValueError("estado")
        briefing = data["briefing"]
        if briefing is not None:
            if (
                not isinstance(briefing, dict)
                or set(briefing) != {"at", "zone", "due", "state"}
                or briefing["state"] not in BRIEFING_STATES
                or isinstance(briefing["due"], bool)
                or not isinstance(briefing["due"], number)
            ):
                raise ValueError("resumo")
            parse_briefing(briefing["at"], briefing["zone"])
            briefing = dict(briefing)
        if not kinds and briefing is None:
            raise ValueError("vazia")
        return {
            "until": float(until),
            "kinds": tuple(kind for kind in KINDS if kind in kinds),
            "remaining": remaining,
            "sent": sent,
            "errors": 0,
            "baseline": ids["baseline"],
            "claimed": ids["claimed"],
            "persistent": True,
            "inflight": data["inflight"],
            "briefing": briefing,
        }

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
                    self._advance_briefing(grant, now)
                    self._save_quietly(grant)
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
                if not self._claim_saved(grant):
                    return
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
                if not self._claim_saved(grant):
                    return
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
            if current:
                self._grant["inflight"] = False
            if outcome is EffectState.CONFIRMED:
                if current:
                    self._grant["sent"] += 1
                    if kind == "briefing":
                        self._grant["briefing"]["state"] = "sent"
                        self._advance_briefing(self._grant, self._clock())
                    self._save_quietly(self._grant)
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
