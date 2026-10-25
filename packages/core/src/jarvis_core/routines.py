"""Rotinas locais declarativas; nunca executam nem geram tarefas sozinhas."""
from __future__ import annotations

import json
from pathlib import Path
import re
from datetime import date, timedelta
from hashlib import sha256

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
        return self._failed("Proposta de rotina inválida.")

    def list(self) -> tuple[dict[str, str], ...]:
        if not self._directory.exists(): return ()
        return tuple(item for path in sorted(self._directory.glob("*.json")) if (item := self._read(path.stem)) is not None)

    def get(self, routine_id: str) -> dict[str, str] | None: return self._read(routine_id)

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
