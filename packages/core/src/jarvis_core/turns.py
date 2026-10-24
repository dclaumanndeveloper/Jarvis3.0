"""Contratos de turnos e propostas sem acesso a ferramentas ou interface."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Mapping
from uuid import uuid4


class TurnStatus(StrEnum):
    RECEIVED = "received"
    RESPONDED = "responded"
    AWAITING_APPROVAL = "awaiting_approval"
    CANCELLED = "cancelled"


def _safe_parameters(value: Mapping[str, object]) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ValueError("Parâmetros da ação devem ser um objeto.")
    if len(value) > 32:
        raise ValueError("Ação excede o limite de parâmetros.")
    for key in value:
        if not isinstance(key, str) or not key.isidentifier() or key.startswith("_"):
            raise ValueError("Nome de parâmetro inválido.")
    return MappingProxyType(dict(value))


@dataclass(frozen=True, slots=True)
class ActionProposal:
    """Uma intenção revisável; criar esta classe não produz nenhum efeito."""

    capability: str
    action: str
    parameters: Mapping[str, object] = field(default_factory=dict)
    summary: str = ""
    id: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self) -> None:
        if (
            not isinstance(self.capability, str)
            or not isinstance(self.action, str)
            or not self.capability.isidentifier()
            or not self.action.isidentifier()
        ):
            raise ValueError("Capability ou ação inválida.")
        if not self.summary.strip() or len(self.summary) > 500:
            raise ValueError("A proposta exige um resumo entre 1 e 500 caracteres.")
        object.__setattr__(self, "parameters", _safe_parameters(self.parameters))


@dataclass(frozen=True, slots=True)
class Turn:
    """Registro de uma interação, sem assumir que texto da IA autoriza ação."""

    text: str
    status: TurnStatus = TurnStatus.RECEIVED
    id: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self) -> None:
        if not isinstance(self.text, str) or not self.text.strip() or len(self.text) > 10_000:
            raise ValueError("Texto do turno deve conter entre 1 e 10000 caracteres.")
