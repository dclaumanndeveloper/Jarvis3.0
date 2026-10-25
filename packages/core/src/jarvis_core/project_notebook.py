"""Objetivos, decisões e retomada no workspace do projeto."""
import json
from pathlib import Path
from datetime import datetime, timezone
from .receipts import EffectState, ExecutionReceipt


class ProjectNotebook:
    FIELDS = ("objective", "description", "stopping_point", "next_step")

    def __init__(self, directory: Path):
        self.path = directory / "project-notebook.json"
        if not self.path.is_absolute():
            raise ValueError("Workspace deve ser absoluto.")

    def read(self):
        if not self.path.exists():
            return {**dict.fromkeys(self.FIELDS, ""), "decisions": []}
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or any(not isinstance(data.get(key), str) for key in self.FIELDS) or not isinstance(data.get("decisions"), list):
            raise ValueError("Caderno de projeto inválido.")
        return data

    def __call__(self, proposal):
        if proposal.capability != "projects" or proposal.action not in {"update", "decision"}:
            return ExecutionReceipt(EffectState.FAILED, "Proposta de projeto inválida.", {"execution_skipped": True})
        data = self.read()
        if proposal.action == "update":
            values = {key: proposal.parameters.get(key) for key in self.FIELDS}
            if any(not isinstance(value, str) or len(value) > 4000 for value in values.values()):
                return ExecutionReceipt(EffectState.FAILED, "Campos do projeto inválidos.", {"execution_skipped": True})
            data.update(values)
        else:
            text = proposal.parameters.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > 4000 or len(data["decisions"]) >= 500:
                return ExecutionReceipt(EffectState.FAILED, "Decisão inválida ou limite atingido.", {"execution_skipped": True})
            data["decisions"].append({"text": text.strip(), "recorded_at": datetime.now(timezone.utc).isoformat()})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        temporary.replace(self.path)
        return ExecutionReceipt(EffectState.CONFIRMED, "Caderno do projeto atualizado.", {"state_verified": True})
