"""Reindexação e rollback confirmados; originais nunca são restaurados pelo índice."""
from contextlib import closing
from pathlib import Path
import sqlite3

from .memory import MemoryError
from .project_notebook import ProjectNotebook
from .receipts import EffectState, ExecutionReceipt


class MemoryMaintenance:
    def __init__(self, memory, notes, tasks, runtime, workspace: Path):
        self.memory, self.notes, self.tasks, self.runtime = memory, notes, tasks, runtime
        self.workspace = workspace
        self.directory = workspace / "memory-snapshots"
        self.previous = self.directory / "previous.sqlite3"

    def _safe(self, path):
        if self.directory.is_symlink() or path.is_symlink() or path.with_suffix(".tmp").is_symlink():
            raise ValueError("Snapshot inválido.")

    def _copy(self, source, destination):
        self._safe(source)
        self._safe(destination)
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original:
            if original.execute("PRAGMA quick_check").fetchone()[0] != "ok" or original.execute("PRAGMA user_version").fetchone()[0] != self.memory._SCHEMA_VERSION:
                raise ValueError("Snapshot corrompido ou incompatível.")
            temporary = destination.with_suffix(".tmp")
            with closing(sqlite3.connect(temporary)) as target:
                original.backup(target)
            temporary.replace(destination)

    def info(self):
        self._safe(self.previous)
        with self.memory._connection() as connection:
            counts = dict(connection.execute("SELECT source, COUNT(*) FROM memory_entries GROUP BY source"))
            excluded = connection.execute("SELECT COUNT(*) FROM memory_exclusions").fetchone()[0]
        return {"counts": counts, "excluded": excluded, "conversation_retention": self.memory.conversation_retention(), "frozen": self.memory.snapshot_frozen(), "can_rollback": self.previous.is_file(), "snapshot_at": self.previous.stat().st_mtime if self.previous.is_file() else None}

    def __call__(self, proposal):
        if proposal.capability != "memory" or proposal.action not in {"reindex", "rollback"}:
            return ExecutionReceipt(EffectState.FAILED, "Manutenção inválida.", {"execution_skipped": True})
        try:
            self._safe(self.previous)
            self.directory.mkdir(parents=True, exist_ok=True)
            if proposal.action == "reindex":
                self._copy(self.memory.path, self.previous)
                try:
                    self.memory.freeze_snapshot(False)
                    self.memory.refresh(self.notes, self.tasks, self.runtime.recent_messages(100), notebook=ProjectNotebook(self.workspace))
                except (ValueError, OSError, MemoryError):
                    self._copy(self.previous, self.memory.path)
                    raise
                message = "Índice reconstruído; snapshot anterior preservado. Arquivos originais não foram alterados."
            else:
                if not self.previous.is_file():
                    raise ValueError("Não há snapshot anterior para restaurar.")
                self._copy(self.memory.path, self.directory / "pre-rollback.sqlite3")
                self._copy(self.previous, self.memory.path)
                self.memory.freeze_snapshot(True)
                message = "Índice anterior restaurado e congelado. Reindexe para voltar a refletir os dados atuais. Originais preservados."
        except (ValueError, OSError, MemoryError, sqlite3.Error) as exc:
            return ExecutionReceipt(EffectState.FAILED, str(exc), {"execution_skipped": True})
        return ExecutionReceipt(EffectState.CONFIRMED, message, {"state_verified": True})
