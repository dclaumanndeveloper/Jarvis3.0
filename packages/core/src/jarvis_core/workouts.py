"""Importação revisada de treinos locais com digest e merge atômico."""
import csv
from dataclasses import asdict
import hashlib
import json
from pathlib import Path

from .workout_formats import load_workouts, parse_workouts, read_export, _MAX_FILE_BYTES, _MAX_SESSIONS
from .receipts import EffectState, ExecutionReceipt


class Workouts:
    def __init__(self, workspace: Path):
        self.path = workspace / "workouts.json"
        if not self.path.is_absolute():
            raise ValueError("Workspace deve ser absoluto.")

    def records(self):
        if self.path.is_symlink(): raise ValueError("Histórico inválido.")
        return load_workouts(self.path) if self.path.exists() else []

    def history(self, offset=0):
        if type(offset) is not int or offset < 0: raise ValueError("Página inválida.")
        records = self.records()
        rows = []
        for record in list(reversed(records))[offset:offset + 50]:
            rows.append({**asdict(record), "started_at": record.started_at.isoformat()})
        return {"total": len(records), "offset": offset, "sessions": rows}

    def preview(self, filename, source=""):
        if not isinstance(filename, str) or len(filename) > 4000 or filename.startswith(("\\\\", "//")):
            raise ValueError("Selecione um arquivo local absoluto.")
        path = Path(filename)
        if not path.is_absolute() or path.is_symlink() or not path.is_file() or path.suffix.lower() not in {".json", ".csv"}:
            raise ValueError("Arquivo JSON/CSV absoluto inválido.")
        if not isinstance(source, str) or len(source) > 80:
            raise ValueError("Fonte até 80 caracteres.")
        with path.open("rb") as stream:
            raw = stream.read(_MAX_FILE_BYTES + 1)
        incoming = read_export(path, source.strip() or None, raw=raw)
        counts, payload = self.merge(incoming)
        return {"path": filename, "source": source, "fingerprint": hashlib.sha256(raw).hexdigest(), **counts}, payload

    def merge(self, incoming):
        """Counts and the merged history; nothing is replaced and nothing is written."""
        records = {}
        for record in self.records():
            key = (record.started_at, record.activity.casefold(), record.source.casefold())
            if key in records and records[key] != record: raise ValueError("Histórico contém conflito; originais preservados.")
            records[key] = record
        added = duplicates = 0
        for record in incoming:
            key = (record.started_at, record.activity.casefold(), record.source.casefold())
            if key in records:
                if records[key] != record: raise ValueError("Mesmo início, atividade e fonte com valores conflitantes. Nenhum dado foi substituído.")
                duplicates += 1
            else:
                records[key] = record
                added += 1
        if len(records) > _MAX_SESSIONS: raise ValueError("Histórico excederia 1.000 treinos. Nenhum dado foi descartado.")
        sessions = [{**asdict(record), "started_at": record.started_at.isoformat()} for record in sorted(records.values(), key=lambda item: item.started_at)]
        payload = {"schema_version": 1, "source": "histórico local", "sessions": sessions}
        parse_workouts(payload)
        if len(json.dumps(payload, ensure_ascii=False).encode()) > _MAX_FILE_BYTES:
            raise ValueError("Histórico excederia 2 MiB.")
        return {"added": added, "duplicates": duplicates, "total": len(records)}, payload

    def write(self, payload):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        if temporary.is_symlink(): raise ValueError("Arquivo temporário inválido.")
        temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        temporary.replace(self.path)

    def __call__(self, proposal):
        if proposal.capability != "health" or proposal.action != "import_workouts":
            return ExecutionReceipt(EffectState.FAILED, "Importação inválida.", {"execution_skipped": True})
        try:
            preview, payload = self.preview(proposal.parameters.get("path"), proposal.parameters.get("source", ""))
            if preview["fingerprint"] != proposal.parameters.get("fingerprint"):
                raise ValueError("O arquivo mudou desde a prévia. Faça nova revisão.")
            if preview["added"]:
                self.write(payload)
        except (ValueError, TypeError, csv.Error) as exc:
            return ExecutionReceipt(EffectState.FAILED, str(exc), {"execution_skipped": True})
        return ExecutionReceipt(EffectState.CONFIRMED, f"Treinos importados: {preview['added']}; repetidos: {preview['duplicates']}; total: {preview['total']}.", {"state_verified": True})
