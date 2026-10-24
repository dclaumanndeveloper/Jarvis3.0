"""Executor de notas locais: deliberadamente pequeno e sem acesso à rede."""

from __future__ import annotations

from pathlib import Path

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
        if proposal.capability != "notes" or proposal.action != "create" or not isinstance(content, str):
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
