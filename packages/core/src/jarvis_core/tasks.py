"""Tarefas locais estruturadas; mutações chegam apenas por propostas aprovadas."""

from __future__ import annotations

import json
from pathlib import Path
import re
from uuid import uuid4
from datetime import date, timedelta

from .receipts import EffectState, ExecutionReceipt
from .turns import ActionProposal


class LocalTaskExecutor:
    def __init__(self, directory: Path) -> None:
        self._directory = Path(directory)
        if not self._directory.is_absolute():
            raise ValueError("Diretório de tarefas deve ser absoluto.")

    def __call__(self, proposal: ActionProposal) -> ExecutionReceipt:
        if proposal.capability != "tasks":
            return self._failed("Proposta de tarefa inválida.")
        if proposal.action == "create":
            return self._create(proposal)
        if proposal.action == "complete":
            return self._complete(proposal)
        if proposal.action == "reopen":
            return self._reopen(proposal)
        if proposal.action == "update":
            return self._update(proposal)
        if proposal.action == "delete":
            return self._delete(proposal)
        if proposal.action == "progress":
            return self._progress(proposal)
        return self._failed("Proposta de tarefa inválida.")

    def list(self) -> tuple[dict[str, str], ...]:
        if not self._directory.exists():
            return ()
        tasks = []
        for path in self._directory.glob("*.json"):
            item = self._read(path.stem)
            if item is not None:
                tasks.append(item)
        return tuple(sorted(tasks, key=lambda item: (item["status"] == "completed", item["due_date"] or "9999-12-31", item["id"])))

    def summary(self, *, today: date | None = None) -> dict[str, int]:
        current = today or date.today()
        items = self.list()
        open_tasks = [item for item in items if item["status"] == "open" and item["phase"] == "active"]
        due_dates = [date.fromisoformat(item["due_date"]) for item in open_tasks if item["due_date"]]
        return {
            "open": len(open_tasks),
            "completed": sum(item["status"] == "completed" for item in items),
            "overdue": sum(item < current for item in due_dates),
            "due_today": sum(item == current for item in due_dates),
            "due_next_7_days": sum(current < item <= current + timedelta(days=7) for item in due_dates),
        }

    def search(self, query: str, status: str = "all") -> tuple[dict[str, str], ...]:
        normalized = query.casefold().strip()
        if not normalized or len(normalized) > 200 or status not in {"all", "open", "completed"}:
            return ()
        return tuple(item for item in self.list() if (status == "all" or item["status"] == status) and normalized in item["title"].casefold())

    def alerts(self, *, today: date | None = None) -> tuple[dict[str, str], ...]:
        current = today or date.today()
        alerts = []
        for item in self.list():
            if item["status"] != "open" or item["phase"] != "active" or not item["due_date"]:
                continue
            due = date.fromisoformat(item["due_date"])
            kind = "overdue" if due < current else "today" if due == current else "upcoming" if due <= current + timedelta(days=7) else None
            if kind is not None:
                alerts.append({"id": item["id"], "title": item["title"], "due_date": item["due_date"], "kind": kind})
        return tuple(sorted(alerts, key=lambda item: (item["due_date"], item["title"])))

    def _create(self, proposal: ActionProposal) -> ExecutionReceipt:
        title = proposal.parameters.get("title")
        if not isinstance(title, str) or not title.strip() or len(title) > 500:
            return self._failed("Título da tarefa inválido.")
        due_date = proposal.parameters.get("due_date")
        assignee = proposal.parameters.get("assignee", "")
        if not isinstance(assignee, str) or len(assignee) > 120:
            return self._failed("Responsável inválido.")
        if due_date is not None and (not isinstance(due_date, str) or not self._valid_due_date(due_date)):
            return self._failed("Prazo da tarefa inválido.")
        self._directory.mkdir(parents=True, exist_ok=True)
        identifier = proposal.parameters.get("occurrence_id", proposal.id)
        path = self._path(identifier)
        if path is None:
            return self._failed("Identificador de ocorrência inválido.")
        if identifier != proposal.id:
            ledger = self._directory / "occurrences"
            ledger.mkdir(exist_ok=True)
            try:
                with (ledger / identifier).open("x", encoding="utf-8") as marker:
                    marker.write(proposal.id)
            except FileExistsError:
                return self._failed("Esta ocorrência já foi preparada; confira as tarefas e a auditoria.")
        assert path is not None
        try:
            with path.open("x", encoding="utf-8") as file:
                json.dump({"id": identifier, "title": title.strip(), "status": "open", "due_date": due_date, "assignee": assignee.strip()}, file, ensure_ascii=False)
        except FileExistsError:
            return self._failed("Uma tarefa com este identificador já existe.")
        return ExecutionReceipt(EffectState.CONFIRMED, "Tarefa local criada.", {"state_verified": True, "task_id": identifier})

    def _complete(self, proposal: ActionProposal) -> ExecutionReceipt:
        task_id = proposal.parameters.get("task_id")
        task = self._read(task_id)
        path = self._path(task_id)
        if task is None or path is None:
            return self._failed("Tarefa não encontrada.")
        if task["status"] == "completed":
            return self._failed("Tarefa já está concluída.")
        if task["phase"] != "active" or any(not step["done"] for step in task["steps"]):
            return self._failed("Retome a tarefa e conclua suas etapas antes de finalizar.")
        task["status"] = "completed"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(task, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)
        return ExecutionReceipt(EffectState.CONFIRMED, "Tarefa marcada como concluída.", {"state_verified": True, "task_id": task_id})

    def _reopen(self, proposal: ActionProposal) -> ExecutionReceipt:
        """The inverse of completing: only a completed task, with every other field left as it was."""
        task_id = proposal.parameters.get("task_id")
        task = self._read(task_id)
        path = self._path(task_id)
        if task is None or path is None:
            return self._failed("Tarefa não encontrada.")
        if task["status"] != "completed":
            return self._failed("Tarefa não está concluída.")
        task["status"] = "open"
        self._write(path, task)
        if (self._read(task_id) or {}).get("status") != "open":
            return ExecutionReceipt(EffectState.UNCERTAIN, "Não foi possível confirmar a reabertura da tarefa.", {})
        return ExecutionReceipt(EffectState.CONFIRMED, "Tarefa reaberta.", {"state_verified": True, "task_id": task_id})

    def _update(self, proposal: ActionProposal) -> ExecutionReceipt:
        task_id, title, due_date = proposal.parameters.get("task_id"), proposal.parameters.get("title"), proposal.parameters.get("due_date")
        task, path = self._read(task_id), self._path(task_id)
        if task is None or path is None or not isinstance(title, str) or not title.strip() or len(title) > 500:
            return self._failed("Atualização de tarefa inválida.")
        if due_date is not None and (not isinstance(due_date, str) or not self._valid_due_date(due_date)):
            return self._failed("Prazo da tarefa inválido.")
        task.update({"title": title.strip(), "due_date": due_date or ""})
        self._write(path, task)
        return ExecutionReceipt(EffectState.CONFIRMED, "Tarefa local atualizada.", {"state_verified": True, "task_id": task_id})

    def _delete(self, proposal: ActionProposal) -> ExecutionReceipt:
        task_id, path = proposal.parameters.get("task_id"), self._path(proposal.parameters.get("task_id"))
        if self._read(task_id) is None or path is None:
            return self._failed("Tarefa não encontrada.")
        path.unlink()
        return ExecutionReceipt(EffectState.CONFIRMED, "Tarefa local excluída.", {"state_verified": True, "task_id": task_id})

    def _progress(self, proposal: ActionProposal) -> ExecutionReceipt:
        identifier = proposal.parameters.get("task_id")
        task, path = self._read(identifier), self._path(identifier)
        if task is None or path is None or task["status"] == "completed":
            return self._failed("Tarefa indisponível para alterar progresso.")
        operation = proposal.parameters.get("operation")
        if operation == "assign":
            assignee = proposal.parameters.get("assignee")
            if not isinstance(assignee, str) or len(assignee) > 120:
                return self._failed("Responsável inválido.")
            task["assignee"] = assignee.strip()
        elif operation in {"pause", "cancel", "resume"}:
            target = {"pause": "paused", "cancel": "cancelled", "resume": "active"}[operation]
            if task["phase"] == target:
                return self._failed("A tarefa já está neste estado.")
            task["phase"] = target
        elif task["phase"] != "active":
            return self._failed("Retome a tarefa antes de alterar etapas.")
        elif operation == "add":
            title = proposal.parameters.get("title")
            if not isinstance(title, str) or not title.strip() or len(title) > 500 or len(task["steps"]) >= 100:
                return self._failed("Etapa inválida ou limite de 100 etapas atingido.")
            task["steps"].append({"id": uuid4().hex, "title": title.strip(), "done": False})
        elif operation == "toggle":
            step = next((step for step in task["steps"] if step["id"] == proposal.parameters.get("step_id")), None)
            done = proposal.parameters.get("done")
            if step is None or not isinstance(done, bool):
                return self._failed("Etapa inválida.")
            step["done"] = done
        else:
            return self._failed("Operação de progresso inválida.")
        self._write(path, task)
        return ExecutionReceipt(EffectState.CONFIRMED, "Progresso da tarefa atualizado.", {"state_verified": True, "task_id": identifier})

    @staticmethod
    def _write(path: Path, task: dict[str, str]) -> None:
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(task, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)

    def _read(self, task_id: object) -> dict[str, str] | None:
        path = self._path(task_id)
        if path is None or not path.is_file() or path.is_symlink():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict) or data.get("id") != task_id or data.get("status") not in {"open", "completed"}:
            return None
        if not isinstance(data.get("title"), str) or not data["title"].strip() or len(data["title"]) > 500:
            return None
        due_date = data.get("due_date")
        if due_date == "":
            due_date = None
        if due_date is not None and (not isinstance(due_date, str) or not self._valid_due_date(due_date)):
            return None
        phase, steps = data.get("phase", "active"), data.get("steps", [])
        if phase not in {"active", "paused", "cancelled"} or not isinstance(steps, list) or len(steps) > 100:
            return None
        if any(not isinstance(step, dict) or not isinstance(step.get("id"), str) or not isinstance(step.get("title"), str) or not isinstance(step.get("done"), bool) for step in steps):
            return None
        assignee = data.get("assignee", "")
        if not isinstance(assignee, str) or len(assignee) > 120:
            return None
        return {"id": data["id"], "title": data["title"], "status": data["status"], "due_date": due_date or "", "phase": phase, "steps": steps, "assignee": assignee}

    def _path(self, task_id: object) -> Path | None:
        return self._directory / f"{task_id}.json" if isinstance(task_id, str) and re.fullmatch(r"[0-9a-f]{32}", task_id) else None

    @staticmethod
    def _failed(message: str) -> ExecutionReceipt:
        return ExecutionReceipt(EffectState.FAILED, message, {"execution_skipped": True})

    @staticmethod
    def _valid_due_date(value: str) -> bool:
        try:
            date.fromisoformat(value)
        except ValueError:
            return False
        return len(value) == 10
