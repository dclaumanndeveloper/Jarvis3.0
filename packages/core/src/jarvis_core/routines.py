"""Rotinas locais declarativas; nunca executam nem geram tarefas sozinhas."""
from __future__ import annotations

import json
from pathlib import Path
import re
from datetime import date, timedelta
from hashlib import sha256
import calendar

from .receipts import EffectState, ExecutionReceipt
from .turns import ActionProposal


class LocalRoutineExecutor:
    _FREQUENCIES = {"weekly", "monthly"}

    def __init__(self, directory: Path) -> None:
        self._directory = Path(directory)
        if not self._directory.is_absolute(): raise ValueError("Diretório de rotinas deve ser absoluto.")

    def __call__(self, proposal: ActionProposal) -> ExecutionReceipt:
        if proposal.capability != "routines": return self._failed("Proposta de rotina inválida.")
        if proposal.action == "create": return self._create(proposal)
        if proposal.action == "delete": return self._delete(proposal)
        if proposal.action == "schedule": return self._schedule(proposal)
        return self._failed("Proposta de rotina inválida.")

    def list(self) -> tuple[dict[str, str], ...]:
        if not self._directory.exists(): return ()
        return tuple(item for path in sorted(self._directory.glob("*.json")) if (item := self._read(path.stem)) is not None)

    def get(self, routine_id: str) -> dict[str, str] | None: return self._read(routine_id)

    def schedules(self, *, today: date | None = None) -> list[dict]:
        result = []
        for routine in self.list():
            path = self._directory / (routine["id"] + ".schedule")
            if path.exists():
                try:
                    value = json.loads(path.read_text(encoding="utf-8"))
                    due = date.fromisoformat(value["next_date"])
                    if not isinstance(value["enabled"], bool): raise ValueError()
                    state = "failed" if value.get("failure") else "paused" if not value["enabled"] else "overdue" if due < (today or date.today()) else "ready"
                    result.append({**routine, **value, "state": state})
                except (OSError, ValueError, TypeError, KeyError):
                    result.append({**routine, "enabled": False, "next_date": "", "state": "failed", "failure": "Arquivo de agendamento inválido; revise uma nova data."})
        return result

    def _schedule(self, proposal: ActionProposal) -> ExecutionReceipt:
        identifier = proposal.parameters.get("routine_id")
        if self.get(identifier) is None:
            return self._failed("Rotina não encontrada.")
        try:
            start = date.fromisoformat(proposal.parameters.get("start_date"))
        except (TypeError, ValueError):
            return self._failed("Data inválida.")
        enabled = proposal.parameters.get("enabled")
        if not isinstance(enabled, bool):
            return self._failed("Estado inválido.")
        self._save_schedule(identifier, {"next_date": start.isoformat(), "anchor_day": start.day, "enabled": enabled})
        return ExecutionReceipt(EffectState.CONFIRMED, "Agendamento atualizado.", {"state_verified": True})

    def _save_schedule(self, identifier: str, value: dict) -> None:
        path = self._directory / (identifier + ".schedule")
        temporary = path.with_suffix(".schedule.tmp")
        temporary.write_text(json.dumps(value), encoding="utf-8")
        temporary.replace(path)

    def tick(self, tasks, *, today: date | None = None, audit=None) -> None:
        current = today or date.today()
        for schedule in self.schedules(today=current):
            if schedule["state"] == "failed": continue
            due = date.fromisoformat(schedule["next_date"])
            if not schedule["enabled"] or due != current:
                continue  # Past dates require a reviewed reschedule, never a catch-up burst.
            occurrence = self.occurrence(schedule["id"], today=due)
            try:
                receipt = tasks(ActionProposal("tasks", "create", occurrence, "Ocorrência local autorizada pela rotina."))
            except Exception:
                receipt = ExecutionReceipt(EffectState.UNCERTAIN, "Geração interrompida; confira a tarefa antes de retomar.")
            if audit is not None:
                audit(f"Rotina automática: {schedule['title']} · {due.isoformat()}", receipt)
            if receipt.state != EffectState.CONFIRMED:
                schedule["enabled"] = False
                schedule["failure"] = receipt.message
            elif schedule["frequency"] == "weekly":
                schedule["next_date"] = (due + timedelta(days=7)).isoformat()
            else:
                year, month = (due.year + 1, 1) if due.month == 12 else (due.year, due.month + 1)
                schedule["next_date"] = date(year, month, min(schedule["anchor_day"], calendar.monthrange(year, month)[1])).isoformat()
            self._save_schedule(schedule["id"], {key: schedule[key] for key in ("next_date", "anchor_day", "enabled", "failure") if key in schedule})

    def occurrence(self, routine_id: str, *, today: date | None = None) -> dict[str, str]:
        routine = self.get(routine_id)
        if routine is None:
            raise ValueError("Rotina não encontrada.")
        current = today or date.today()
        start = current - timedelta(days=current.weekday()) if routine["frequency"] == "weekly" else current.replace(day=1)
        identifier = sha256(f"{routine_id}:{start.isoformat()}".encode()).hexdigest()[:32]
        return {"occurrence_id": identifier, "title": routine["title"], "due_date": current.isoformat()}

    def _create(self, proposal: ActionProposal) -> ExecutionReceipt:
        title, frequency = proposal.parameters.get("title"), proposal.parameters.get("frequency")
        if not isinstance(title, str) or not title.strip() or len(title) > 500 or frequency not in self._FREQUENCIES: return self._failed("Rotina inválida.")
        normalized = " ".join(title.split()).casefold()
        if any(" ".join(item["title"].split()).casefold() == normalized and item["frequency"] == frequency for item in self.list()):
            return self._failed("Já existe uma rotina com este nome e frequência.")
        self._directory.mkdir(parents=True, exist_ok=True); path = self._path(proposal.id); assert path
        try:
            with path.open("x", encoding="utf-8") as file:
                json.dump({"id": proposal.id, "title": title.strip(), "frequency": frequency}, file, ensure_ascii=False)
        except FileExistsError: return self._failed("Rotina já existe.")
        return ExecutionReceipt(EffectState.CONFIRMED, "Rotina local criada.", {"state_verified": True, "routine_id": proposal.id})

    def _delete(self, proposal: ActionProposal) -> ExecutionReceipt:
        routine_id = proposal.parameters.get("routine_id"); path = self._path(routine_id)
        if path is None or self._read(routine_id) is None: return self._failed("Rotina não encontrada.")
        path.unlink(); return ExecutionReceipt(EffectState.CONFIRMED, "Rotina local excluída.", {"state_verified": True, "routine_id": routine_id})

    def _read(self, routine_id: object) -> dict[str, str] | None:
        path = self._path(routine_id)
        if path is None or not path.is_file() or path.is_symlink(): return None
        try: item = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError): return None
        if not isinstance(item, dict) or item.get("id") != routine_id or not isinstance(item.get("title"), str) or item.get("frequency") not in self._FREQUENCIES: return None
        return {"id": item["id"], "title": item["title"], "frequency": item["frequency"]}

    def _path(self, routine_id: object) -> Path | None:
        return self._directory / f"{routine_id}.json" if isinstance(routine_id, str) and re.fullmatch(r"[0-9a-f]{32}", routine_id) else None
    @staticmethod
    def _failed(message: str) -> ExecutionReceipt: return ExecutionReceipt(EffectState.FAILED, message, {"execution_skipped": True})
