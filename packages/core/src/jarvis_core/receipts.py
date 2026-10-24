"""Recibos explícitos: despacho nunca é confundido com efeito confirmado."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Mapping
from uuid import uuid4


class EffectState(StrEnum):
    DISPATCHED = "dispatched"
    CONFIRMED = "confirmed"
    FAILED = "failed"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True, slots=True)
class ExecutionReceipt:
    """Resultado de uma execução; confirmação exige evidência explícita."""

    state: EffectState
    message: str
    evidence: Mapping[str, object] = field(default_factory=dict)
    id: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self) -> None:
        try:
            state = EffectState(self.state)
        except ValueError as exc:
            raise ValueError("Estado de efeito inválido.") from exc
        if not self.message.strip() or len(self.message) > 1000:
            raise ValueError("Recibo exige uma mensagem entre 1 e 1000 caracteres.")
        if not isinstance(self.evidence, Mapping):
            raise ValueError("Evidência deve ser um objeto.")
        evidence = MappingProxyType(dict(self.evidence))
        if state is EffectState.CONFIRMED and evidence.get("state_verified") is not True:
            raise ValueError("Efeito confirmado exige state_verified=true.")
        if state is EffectState.FAILED and evidence.get("state_verified") is True:
            raise ValueError("Falha não pode declarar efeito verificado.")
        object.__setattr__(self, "state", state)
        object.__setattr__(self, "evidence", evidence)

    @property
    def learnable(self) -> bool:
        return self.evidence.get("execution_skipped") is not True and self.state in {
            EffectState.CONFIRMED,
            EffectState.FAILED,
        }
