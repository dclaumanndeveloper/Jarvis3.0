"""Background sync of the principal calendar, opt-in, with deadline and read ceiling (phase 15.5).

One reviewed confirmation arms it for one loaded account: a fixed window (1 to 14 days from the
moment it is armed), an interval (15 to 240 minutes), a deadline (1 to 72 hours) and a ceiling
of reads (1 to 48). Each run is the same read-only ``sync`` of phase 15.3, never a write.
A autorização (sem token) sobrevive ao reinício enquanto o prazo e o teto valerem; falha
encerra sem nova tentativa. Parar não pede confirmação.
"""

from __future__ import annotations

import secrets
import time
import json
from copy import deepcopy
from datetime import datetime, timezone
from threading import Event, Thread

from .receipts import EffectState, ExecutionReceipt

LIMITS = {
    "days": (1, 14),
    "interval_minutes": (15, 240),
    "hours": (1, 72),
    "max_reads": (1, 48),
}


def plan(parameters, now):
    """Validate the opt-in and fix its window; ``now`` is wall-clock seconds."""
    if not isinstance(parameters, dict):
        raise ValueError("Plano inválido.")
    values = {}
    for key, (low, high) in LIMITS.items():
        value = parameters.get(key)
        if type(value) is not int or not low <= value <= high:
            raise ValueError(
                "Escolha 1–14 dias de janela, intervalo de 15–240 minutos, prazo de 1–72 horas "
                "e de 1 a 48 leituras."
            )
        values[key] = value
    start = int(now // 3600 * 3600)
    end = start + values["days"] * 86400
    values["query"] = {
        "start": datetime.fromtimestamp(start, timezone.utc).isoformat().replace("+00:00", "Z"),
        "end": datetime.fromtimestamp(end, timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    return values


class CalendarBackgroundMixin:
    """Mixed into ``ExternalCalendars``; uses its lock, sessions, worker and sync mirror."""

    def _background_init(self, clock=time.monotonic):
        self._background = {}
        self._background_clock = clock
        self._background_wall = time.time  # fixes the window when armed
        self._background_path = getattr(self, "path", None)
        if self._background_path is not None:
            self._background_path = self._background_path.with_name("calendar-background.json")
        self._restore_background()

    def _restore_background(self):
        path = getattr(self, "_background_path", None)
        if path is None or not path.exists() or path.is_symlink():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict) or raw.get("version") != 1:
            return
        wall = float(self._background_wall())
        now = self._background_clock()
        saved = raw.get("providers") if isinstance(raw.get("providers"), dict) else {}
        for provider, item in saved.items():
            if not isinstance(item, dict):
                continue
            deadline_wall = item.get("deadline_wall")
            if not isinstance(deadline_wall, (int, float)) or deadline_wall <= wall:
                continue
            reads_left = item.get("reads_left")
            if type(reads_left) is not int or reads_left <= 0:
                continue
            query = item.get("query")
            interval = item.get("interval")
            if not isinstance(query, dict) or type(interval) is not int:
                continue
            self._background[provider] = {
                "id": str(item.get("id") or secrets.token_hex(8)),
                "session_id": "",  # rebound after the vault reloads the account
                "query": deepcopy(query),
                "interval": interval,
                "reads_left": reads_left,
                "deadline": now + max(0, deadline_wall - wall),
                "deadline_wall": float(deadline_wall),
                "due": now,
                "last": "Retomada após reinício; a próxima leitura é só consulta.",
                "needs_session": True,
            }

    def _persist_background(self):
        path = getattr(self, "_background_path", None)
        if path is None:
            return
        wall = float(self._background_wall())
        now = self._background_clock()
        providers = {}
        for provider, state in self._background.items():
            deadline_wall = state.get("deadline_wall")
            if not isinstance(deadline_wall, (int, float)):
                deadline_wall = wall + max(0, state["deadline"] - now)
            providers[provider] = {
                "id": state["id"],
                "query": deepcopy(state["query"]),
                "interval": state["interval"],
                "reads_left": state["reads_left"],
                "deadline_wall": float(deadline_wall),
            }
        payload = {"version": 1, "providers": providers}
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    def _background_public(self, provider):
        state = self._background.get(provider)
        if not state:
            return None
        now = self._background_clock()
        return {
            "query": deepcopy(state["query"]),
            "interval_minutes": state["interval"] // 60,
            "reads_left": state["reads_left"],
            "minutes_left": max(0, int((state["deadline"] - now) // 60)),
            "next_in_minutes": max(0, int((state["due"] - now) // 60)),
            "last": state["last"],
        }

    def _background_summary(self, value):
        return (
            f"Calendário {value['provider']}: LER O CALENDÁRIO PRINCIPAL EM SEGUNDO PLANO, sem "
            f"nova confirmação a cada leitura, a cada {value['interval_minutes']} minutos, por até "
            f"{value['hours']} hora(s) e no máximo {value['max_reads']} leitura(s), na janela "
            f"{value['query']['start']} → {value['query']['end']}. Só leitura (sincronização "
            "incremental); nada é escrito no provedor nem na agenda local. Vale só enquanto o "
            "app estiver aberto e esta conta carregada; qualquer falha encerra, sem nova "
            "tentativa. Dá para parar a qualquer momento, sem confirmação."
        )

    def _arm_background(self, value):
        """Called with the lock held, from a confirmed proposal; touches no network."""
        session = self._sessions.get(value["provider"])
        if session is None or session["id"] != value["session_id"]:
            return ExecutionReceipt(
                EffectState.FAILED, "A conta mudou; revise novamente.", {"execution_skipped": True}
            )
        now = self._background_clock()
        wall = float(self._background_wall())
        self._background[value["provider"]] = {
            "id": secrets.token_hex(8),
            "session_id": session["id"],
            "query": deepcopy(value["query"]),
            "interval": value["interval_minutes"] * 60,
            "reads_left": value["max_reads"],
            "deadline": now + value["hours"] * 3600,
            "deadline_wall": wall + value["hours"] * 3600,
            "due": now,
            "last": "Armada; a primeira leitura acontece em instantes.",
        }
        self._persist_background()
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            "Sincronização em segundo plano armada nesta sessão; só leitura, com prazo e teto.",
            {"state_verified": True},
        )

    def stop_background(self, provider, reason="Parada por você; nenhuma leitura nova."):
        with self._lock:
            state = self._background.pop(provider, None)
            if state:
                self._receipts.append(
                    (
                        f"Calendário {provider}: sincronização em segundo plano encerrada",
                        ExecutionReceipt(EffectState.CONFIRMED, reason, {"state_verified": True}),
                    )
                )
            self._persist_background()
            return state is not None

    def tick_background(self):
        """Called by the serial API loop: start at most one due read, never two at once."""
        with self._lock:
            if self._closed:
                return
            now = self._background_clock()
            for provider in sorted(self._background):
                state = self._background[provider]
                session = self._sessions.get(provider)
                if session is None and state.get("needs_session"):
                    try:
                        connection = self.vault.load(provider)
                    except Exception:
                        continue
                    if not connection:
                        continue
                    session_id = secrets.token_hex(8)
                    self._sessions[provider] = {"id": session_id, "connection": connection}
                    state["session_id"] = session_id
                    state["needs_session"] = False
                    session = self._sessions[provider]
                    self._persist_background()
                if session is None or (
                    state.get("session_id") and session["id"] != state["session_id"]
                ):
                    self.stop_background(provider, "A conta mudou ou foi desconectada; encerrada.")
                    continue
                if now >= state["deadline"]:
                    self.stop_background(provider, "Prazo da autorização atingido; encerrada.")
                    continue
                if state["reads_left"] <= 0:
                    self.stop_background(provider, "Teto de leituras atingido; encerrada.")
                    continue
                if now < state["due"] or self._busy:
                    continue
                sync = self._sync.get(provider)
                value = {
                    "provider": provider,
                    "action": "sync",
                    "query": deepcopy(state["query"]),
                    "incremental": bool(
                        sync
                        and sync["session_id"] == session["id"]
                        and sync["query"] == state["query"]
                        and sync["token"]
                    ),
                    "background": state["id"],
                }
                if value["incremental"]:
                    value["sync_token"] = sync["token"]
                state["reads_left"] -= 1
                state["due"] = now + state["interval"]
                state["last"] = "Leitura em andamento."
                self._persist_background()
                self._busy, self._cancel = True, Event()
                self._message = "Sincronização em segundo plano em andamento (só leitura)."
                connection = deepcopy(session["connection"])
                thread = Thread(
                    target=self._background_run,
                    args=(value, connection, self._cancel),
                    daemon=True,
                    name="jarvis-calendar-background",
                )
                self._thread = thread
                try:
                    thread.start()
                except RuntimeError:
                    self._busy = False
                    self.stop_background(provider, "Não foi possível iniciar a leitura; encerrada.")
                return

    def _background_run(self, value, connection, cancel):
        provider = value["provider"]
        try:
            result = self.worker({"kind": "operation", **value, "connection": connection}, cancel)
            from .calendar_auth import validate_connection

            updated = validate_connection(result["connection"], provider)
            if (
                updated["subject"] != connection["subject"]
                or updated["writable"] != connection["writable"]
            ):
                raise ValueError("Conta/permissão mudou.")
            if updated != connection:
                self.vault.save(provider, updated)
            with self._lock:
                state = self._background.get(provider)
                session = self._sessions.get(provider)
                if (
                    cancel.is_set()
                    or self._closed
                    or not state
                    or state["id"] != value["background"]
                    or not session
                ):
                    return
                session["connection"] = updated
                self._apply_sync(provider, value, result)
                snapshot = self._snapshots.get(provider)
                if snapshot:  # fresh until the next read is due
                    snapshot["expires"] = max(snapshot["expires"], state["due"] + 300)
                state["last"] = self._sync_message or "Leitura concluída."
                self._message = state["last"]
                self._receipts.append(
                    (
                        f"Calendário {provider}: leitura em segundo plano",
                        ExecutionReceipt(
                            EffectState.CONFIRMED, state["last"], {"state_verified": True}
                        ),
                    )
                )
        except Exception:  # any failure stops the authorization; nothing is retried
            with self._lock:
                self.stop_background(
                    provider,
                    "Leitura em segundo plano falhou; autorização encerrada, sem nova tentativa. "
                    "Confira a conta e arme de novo se quiser.",
                )
                self._message = "Sincronização em segundo plano encerrada após falha."
        finally:
            with self._lock:
                self._busy = False
                self.publish()
