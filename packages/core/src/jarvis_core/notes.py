"""Executor de notas locais: deliberadamente pequeno e sem acesso à rede."""

from __future__ import annotations

from pathlib import Path
import re

from .receipts import EffectState, ExecutionReceipt
from .turns import ActionProposal


class LocalNoteExecutor:
    """Grava uma nota nova somente após a aprovação ter chegado ao runtime."""

    def __init__(self, directory: Path) -> None:
        self._directory = Path(directory)
        if not self._directory.is_absolute():
            raise ValueError("Diretório de notas deve ser absoluto.")

    def __call__(self, proposal: ActionProposal) -> ExecutionReceipt:
        content = proposal.parameters.get("content")
        if proposal.capability != "notes":
            return ExecutionReceipt(EffectState.FAILED, "Proposta de nota inválida.", {"execution_skipped": True})
        if proposal.action == "delete":
            return self._delete(proposal)
        if proposal.action != "create" or not isinstance(content, str):
            return ExecutionReceipt(EffectState.FAILED, "Proposta de nota inválida.", {"execution_skipped": True})
        content = content.strip()
        if not content or len(content) > 10_000:
            return ExecutionReceipt(EffectState.FAILED, "Conteúdo da nota inválido.", {"execution_skipped": True})
        self._directory.mkdir(parents=True, exist_ok=True)
        path = self._directory / f"{proposal.id}.txt"
        try:
            with path.open("x", encoding="utf-8", newline="\n") as note:
                note.write(content + "\n")
        except FileExistsError:
            return ExecutionReceipt(EffectState.FAILED, "Uma nota com este identificador já existe.", {"execution_skipped": True})
        return ExecutionReceipt(
            EffectState.CONFIRMED,
            "Nota local salva.",
            {"state_verified": True, "note_id": proposal.id, "storage": "local"},
        )

    def list(self) -> tuple[dict[str, str], ...]:
        if not self._directory.exists():
            return ()
        items = []
        for path in sorted(self._directory.glob("*.txt"), key=lambda item: item.stat().st_mtime, reverse=True):
            note_id = path.stem
            if self._valid_id(note_id) and path.is_file() and not path.is_symlink():
                content = path.read_text(encoding="utf-8")[:10_000].rstrip()
                items.append({"id": note_id, "preview": content.replace("\n", " ")[:160]})
        return tuple(items)

    def read(self, note_id: str) -> str | None:
        path = self._path(note_id)
        if path is None or not path.is_file() or path.is_symlink():
            return None
        return path.read_text(encoding="utf-8")[:10_000].rstrip()

    def search(self, query: str) -> tuple[dict[str, str], ...]:
        normalized = query.casefold().strip()
        if not normalized or len(normalized) > 200:
            return ()
        return tuple(item for item in self.list() if normalized in (self.read(item["id"]) or "").casefold())

    def _delete(self, proposal: ActionProposal) -> ExecutionReceipt:
        note_id = proposal.parameters.get("note_id")
        path = self._path(note_id)
        if path is None or not path.is_file() or path.is_symlink():
            return ExecutionReceipt(EffectState.FAILED, "Nota não encontrada.", {"execution_skipped": True})
        path.unlink()
        return ExecutionReceipt(EffectState.CONFIRMED, "Nota local excluída.", {"state_verified": True, "note_id": note_id})

    def _path(self, note_id: object) -> Path | None:
        return self._directory / f"{note_id}.txt" if isinstance(note_id, str) and self._valid_id(note_id) else None

    @staticmethod
    def _valid_id(note_id: str) -> bool:
        return re.fullmatch(r"[0-9a-f]{32}", note_id) is not None
