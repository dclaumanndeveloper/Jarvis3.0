"""Agendador genérico persistente (once, interval, cron) com checagem de autonomia."""

from __future__ import annotations

import json
import math
import os
import secrets
import time
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
from zoneinfo import ZoneInfo

from .autonomy import REASONS, Autonomy, Decision

FILE_NAME = "scheduler.json"
VERSION = 1
MAX_FILE_BYTES = 262_144
MAX_TASKS = 50
MAX_LOGS = 200
MAX_PROPOSALS = 50
INTERVAL_MIN = 60
INTERVAL_MAX = 2_592_000
TASK_KINDS = frozenset({"once", "interval", "cron"})
ORIGINS = frozenset({"user", "external"})


class SchedulerError(ValueError):
    """Erro de validação, cron, autonomia ou persistência no agendador."""


def _parse_cron_field(token: str, minimum: int, maximum: int, *, map_seven: bool = False) -> tuple[
    frozenset[int], bool
]:
    if not token:
        raise SchedulerError("Campo cron vazio.")
    is_wildcard = token == "*"
    values: set[int] = set()
    for part in token.split(","):
        if not part:
            raise SchedulerError("Lista cron inválida.")
        if "/" in part:
            pieces = part.split("/")
            if len(pieces) != 2 or not pieces[1].isdigit():
                raise SchedulerError("Passo cron inválido.")
            step = int(pieces[1])
            if step <= 0:
                raise SchedulerError("Passo cron deve ser positivo.")
            base = pieces[0]
        else:
            step = 1
            base = part
        if base == "*":
            start, end = minimum, maximum
        elif "-" in base:
            bounds = base.split("-")
            if len(bounds) != 2 or not bounds[0].isdigit() or not bounds[1].isdigit():
                raise SchedulerError("Intervalo cron inválido.")
            start, end = int(bounds[0]), int(bounds[1])
            upper = 7 if map_seven else maximum
            if start < minimum or end > upper or start > end:
                raise SchedulerError("Intervalo cron fora dos limites.")
        else:
            if not base.isdigit():
                raise SchedulerError("Valor cron inválido.")
            val = int(base)
            upper = 7 if map_seven else maximum
            if val < minimum or val > upper:
                raise SchedulerError("Valor cron fora dos limites.")
            start, end = val, val
        for num in range(start, end + 1, step):
            values.add(0 if (map_seven and num == 7) else num)
    if not values:
        raise SchedulerError("Campo cron sem valores válidos.")
    return frozenset(values), is_wildcard


def validate_cron(expr: str) -> tuple[
    frozenset[int],
    frozenset[int],
    tuple[frozenset[int], bool],
    frozenset[int],
    tuple[frozenset[int], bool],
]:
    """Valida expressão cron de 5 campos (min hora dia mês dia-da-semana)."""
    if not isinstance(expr, str):
        raise SchedulerError("Expressão cron deve ser texto.")
    fields = expr.strip().split()
    if len(fields) != 5:
        raise SchedulerError("Expressão cron deve ter exatamente 5 campos.")
    minutes, _ = _parse_cron_field(fields[0], 0, 59)
    hours, _ = _parse_cron_field(fields[1], 0, 23)
    dom = _parse_cron_field(fields[2], 1, 31)
    months, _ = _parse_cron_field(fields[3], 1, 12)
    dow = _parse_cron_field(fields[4], 0, 6, map_seven=True)
    return minutes, hours, dom, months, dow


def _cron_day_matches(
    dt: datetime,
    dom: tuple[frozenset[int], bool],
    dow: tuple[frozenset[int], bool],
) -> bool:
    dom_vals, dom_wild = dom
    dow_vals, dow_wild = dow
    cron_dow = (dt.weekday() + 1) % 7
    if dom_wild and dow_wild:
        return True
    if dom_wild:
        return cron_dow in dow_vals
    if dow_wild:
        return dt.day in dom_vals
    return (dt.day in dom_vals) or (cron_dow in dow_vals)


def next_cron_time(expr: str, after: datetime) -> datetime:
    """Calcula a próxima ocorrência estritamente após ``after``."""
    minutes, hours, dom, months, dow = validate_cron(expr)
    if after.tzinfo is None:
        after = after.replace(tzinfo=timezone.utc)
    candidate = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    limit = candidate + timedelta(days=366 * 4)
    while candidate <= limit:
        if candidate.month not in months:
            if candidate.month == 12:
                candidate = candidate.replace(
                    year=candidate.year + 1, month=1, day=1, hour=0, minute=0
                )
            else:
                candidate = candidate.replace(
                    month=candidate.month + 1, day=1, hour=0, minute=0
                )
            continue
        if not _cron_day_matches(candidate, dom, dow):
            candidate = (candidate + timedelta(days=1)).replace(hour=0, minute=0)
            continue
        if candidate.hour not in hours:
            candidate = (candidate + timedelta(hours=1)).replace(minute=0)
            continue
        if candidate.minute not in minutes:
            candidate = candidate + timedelta(minutes=1)
            continue
        return candidate
    raise SchedulerError("Nenhuma ocorrência cron encontrada dentro do limite.")


def _validate_zone(name: str) -> ZoneInfo:
    if not isinstance(name, str) or not 1 <= len(name) <= 100:
        raise SchedulerError("Informe um fuso IANA válido.")
    try:
        return ZoneInfo(name)
    except (ValueError, KeyError) as exc:
        raise SchedulerError("Fuso IANA inválido.") from exc


def _clean_text(value: object, label: str, limit: int) -> str:
    if not isinstance(value, str):
        raise SchedulerError(f"{label} deve ser texto.")
    cleaned = value.strip()
    if not cleaned or len(cleaned) > limit:
        raise SchedulerError(f"{label} deve ter entre 1 e {limit} caracteres.")
    if any(ord(ch) < 32 for ch in cleaned):
        raise SchedulerError(f"{label} contém caracteres de controle inválidos.")
    return cleaned


def _decision_message(decision: Decision) -> str:
    if decision.reason in REASONS:
        return REASONS[decision.reason]
    return "Ação limitada; precisa de confirmação."


class GenericScheduler:
    """Agendador persistente com controle por autonomia e registro limitado."""

    def __init__(
        self,
        data_dir: Path,
        *,
        autonomy: Autonomy | None = None,
        clock=time.time,
    ) -> None:
        self.data_dir = Path(data_dir)
        if not self.data_dir.is_absolute():
            raise SchedulerError("Pasta do agendador deve ser absoluta.")
        self.path = self.data_dir / FILE_NAME
        self._autonomy = autonomy
        self._clock = clock
        self._lock = RLock()

    def _empty_state(self) -> dict:
        return {"version": VERSION, "tasks": [], "proposals": [], "logs": []}

    def _read(self) -> dict:
        if self.path.is_symlink():
            raise SchedulerError("Arquivo do agendador inválido.")
        if not self.path.exists():
            return self._empty_state()
        try:
            if self.path.stat().st_size > MAX_FILE_BYTES:
                raise SchedulerError("Arquivo do agendador excede 256 KiB.")
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise SchedulerError("Arquivo do agendador ilegível.") from exc
        if (
            not isinstance(raw, dict)
            or raw.get("version") != VERSION
            or not isinstance(raw.get("tasks"), list)
            or not isinstance(raw.get("proposals"), list)
            or not isinstance(raw.get("logs"), list)
        ):
            raise SchedulerError("Formato do agendador inválido.")
        return raw

    def _write(self, state: dict) -> None:
        encoded = json.dumps(state, ensure_ascii=False, allow_nan=False)
        if len(encoded.encode("utf-8")) > MAX_FILE_BYTES:
            raise SchedulerError("Estado do agendador excede 256 KiB.")
        if self.path.is_symlink():
            raise SchedulerError("Arquivo do agendador inválido.")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{FILE_NAME}.{secrets.token_hex(6)}.tmp")
        try:
            with open(tmp, "x", encoding="utf-8") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.path)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def create_task(
        self,
        name: str,
        kind: str,
        *,
        capability: str,
        action: str,
        sub: str | None = None,
        parameters: dict | None = None,
        run_at: float | int | None = None,
        interval_seconds: int | None = None,
        cron: str | None = None,
        zone: str = "UTC",
        origin: str = "user",
    ) -> dict:
        clean_name = _clean_text(name, "Nome da tarefa", 120)
        if kind not in TASK_KINDS:
            raise SchedulerError("Tipo de agendamento inválido (use once, interval ou cron).")
        clean_cap = _clean_text(capability, "Capacidade", 80)
        clean_action = _clean_text(action, "Ação", 80)
        clean_sub = _clean_text(sub, "Subação", 80) if sub is not None else None
        if origin not in ORIGINS:
            raise SchedulerError("Origem de agendamento inválida.")
        if parameters is not None and not isinstance(parameters, dict):
            raise SchedulerError("Parâmetros devem ser um objeto.")
        tz = _validate_zone(zone)
        now = float(self._clock())

        if kind == "once":
            if (
                isinstance(run_at, bool)
                or not isinstance(run_at, (int, float))
                or not math.isfinite(run_at)
                or run_at <= 0
            ):
                raise SchedulerError("Agendamento once exige run_at válido.")
            next_run = float(run_at)
        elif kind == "interval":
            if (
                isinstance(interval_seconds, bool)
                or not isinstance(interval_seconds, int)
                or not INTERVAL_MIN <= interval_seconds <= INTERVAL_MAX
            ):
                raise SchedulerError(
                    f"Intervalo deve estar entre {INTERVAL_MIN} e {INTERVAL_MAX} segundos."
                )
            next_run = now + interval_seconds
        else:
            if not isinstance(cron, str):
                raise SchedulerError("Agendamento cron exige expressão.")
            validate_cron(cron)
            next_dt = next_cron_time(cron, datetime.fromtimestamp(now, tz))
            next_run = next_dt.timestamp()

        task = {
            "id": secrets.token_hex(12),
            "name": clean_name,
            "kind": kind,
            "capability": clean_cap,
            "action": clean_action,
            "sub": clean_sub,
            "parameters": deepcopy(parameters) if parameters is not None else {},
            "interval_seconds": interval_seconds if kind == "interval" else None,
            "cron": cron.strip() if kind == "cron" and cron else None,
            "zone": zone,
            "origin": origin,
            "state": "active",
            "next_run": next_run,
            "last_run": None,
            "run_count": 0,
            "created_at": now,
        }
        with self._lock:
            state = self._read()
            if len(state["tasks"]) >= MAX_TASKS:
                raise SchedulerError(f"Limite de {MAX_TASKS} tarefas agendadas atingido.")
            state["tasks"].append(task)
            self._write(state)
        return deepcopy(task)

    def _find_task(self, state: dict, task_id: object) -> dict:
        if not isinstance(task_id, str) or not task_id:
            raise SchedulerError("ID de tarefa inválido.")
        found = next((item for item in state["tasks"] if item.get("id") == task_id), None)
        if found is None:
            raise SchedulerError("Tarefa agendada não encontrada.")
        return found

    def pause_task(self, task_id: str) -> dict:
        with self._lock:
            state = self._read()
            task = self._find_task(state, task_id)
            if task["state"] == "completed":
                raise SchedulerError("Tarefa já concluída não pode ser pausada.")
            task["state"] = "paused"
            self._write(state)
            return deepcopy(task)

    def resume_task(self, task_id: str) -> dict:
        with self._lock:
            state = self._read()
            task = self._find_task(state, task_id)
            if task["state"] == "completed":
                raise SchedulerError("Tarefa já concluída não pode ser retomada.")
            task["state"] = "active"
            self._write(state)
            return deepcopy(task)

    def delete_task(self, task_id: str) -> dict:
        with self._lock:
            state = self._read()
            task = self._find_task(state, task_id)
            state["tasks"] = [item for item in state["tasks"] if item.get("id") != task_id]
            self._write(state)
            return deepcopy(task)

    def dismiss_proposal(self, proposal_id: str) -> dict:
        if not isinstance(proposal_id, str) or not proposal_id:
            raise SchedulerError("ID de proposta inválido.")
        with self._lock:
            state = self._read()
            found = next(
                (item for item in state["proposals"] if item.get("id") == proposal_id), None
            )
            if found is None:
                raise SchedulerError("Proposta não encontrada.")
            state["proposals"] = [
                item for item in state["proposals"] if item.get("id") != proposal_id
            ]
            self._write(state)
            return deepcopy(found)

    def list_tasks(self) -> list[dict]:
        with self._lock:
            return deepcopy(self._read()["tasks"])

    def logs(self, limit: int = 50) -> list[dict]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LOGS:
            raise SchedulerError("Limite de logs inválido.")
        with self._lock:
            return deepcopy(self._read()["logs"][-limit:])

    def pending_proposals(self) -> list[dict]:
        with self._lock:
            return deepcopy(self._read()["proposals"])

    def snapshot(self) -> dict:
        with self._lock:
            state = self._read()
            return {
                "tasks": deepcopy(state["tasks"]),
                "proposals": deepcopy(state["proposals"]),
                "logs": deepcopy(state["logs"][-50:]),
                "limits": {
                    "max_tasks": MAX_TASKS,
                    "max_logs": MAX_LOGS,
                    "max_proposals": MAX_PROPOSALS,
                },
            }

    def run_due(self, *, now: float | None = None, executor=None) -> list[dict]:
        """Executa tarefas vencidas permitidas pela autonomia; as demais viram propostas."""
        if now is None:
            current_now = float(self._clock())
        else:
            if (
                isinstance(now, bool)
                or not isinstance(now, (int, float))
                or not math.isfinite(now)
                or now < 0
            ):
                raise SchedulerError("Instante now inválido.")
            current_now = float(now)
        outcomes: list[dict] = []
        with self._lock:
            state = self._read()
            for task in state["tasks"]:
                if task.get("state") != "active":
                    continue
                next_run = task.get("next_run")
                if not isinstance(next_run, (int, float)) or next_run > current_now:
                    continue

                if self._autonomy is not None:
                    decision = self._autonomy.decide(
                        task["capability"],
                        task["action"],
                        task.get("sub"),
                        origin=task.get("origin", "user"),
                    )
                else:
                    decision = Decision(False, 3, None, "level_3")

                entry_status = "proposed"
                proposal_required = True
                proposal_id = None
                note = _decision_message(decision)

                if decision.auto and executor is not None:
                    try:
                        executor(deepcopy(task))
                    except Exception:
                        entry_status = "uncertain"
                        proposal_required = False
                        note = "Efeito incerto; não será repetido sozinho."
                    else:
                        entry_status = "executed"
                        proposal_required = False
                        note = "Executado pela autonomia."
                    if self._autonomy is not None:
                        self._autonomy.record(
                            decision,
                            task["capability"],
                            task["action"],
                            entry_status,
                            f"Agendador: {task['name']}",
                        )
                else:
                    proposal = {
                        "id": secrets.token_hex(12),
                        "task_id": task["id"],
                        "task_name": task["name"],
                        "capability": task["capability"],
                        "action": task["action"],
                        "sub": task.get("sub"),
                        "parameters": deepcopy(task.get("parameters") or {}),
                        "reason": decision.reason if not decision.auto else "no_executor",
                        "message": (
                            note if not decision.auto else "Sem executor automático; confirme."
                        ),
                        "created_at": current_now,
                    }
                    proposal_id = proposal["id"]
                    state["proposals"].append(proposal)
                    if len(state["proposals"]) > MAX_PROPOSALS:
                        state["proposals"] = state["proposals"][-MAX_PROPOSALS:]

                task["last_run"] = current_now
                task["run_count"] = int(task.get("run_count") or 0) + 1
                if task["kind"] == "once":
                    task["state"] = "completed"
                elif task["kind"] == "interval":
                    task["next_run"] = current_now + int(task["interval_seconds"])
                else:
                    tz = _validate_zone(task.get("zone") or "UTC")
                    next_dt = next_cron_time(
                        task["cron"], datetime.fromtimestamp(current_now, tz)
                    )
                    task["next_run"] = next_dt.timestamp()

                log_item = {
                    "id": secrets.token_hex(12),
                    "task_id": task["id"],
                    "task_name": task["name"],
                    "at": current_now,
                    "status": entry_status,
                    "proposal_required": proposal_required,
                    "proposal_id": proposal_id,
                    "reason": decision.reason,
                    "note": note,
                }
                state["logs"].append(log_item)
                if len(state["logs"]) > MAX_LOGS:
                    state["logs"] = state["logs"][-MAX_LOGS:]
                outcomes.append(deepcopy(log_item))

            if outcomes:
                self._write(state)
        return outcomes
