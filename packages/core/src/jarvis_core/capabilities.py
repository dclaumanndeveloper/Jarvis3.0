"""Registro explícito para integrar recursos opcionais sem falhar o boot."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Iterable


class CapabilityState(StrEnum):
    DISABLED = "disabled"
    READY = "ready"
    DEGRADED = "degraded"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class CapabilityStatus:
    name: str
    state: CapabilityState
    detail: str = ""


class CapabilityRegistry:
    """Guarda o último estado publicado de cada capability.

    O registro intencionalmente não carrega módulos, executa subprocessos ou
    contém segredos. Composition roots são responsáveis por ativar adapters.
    """

    def __init__(self, capabilities: Iterable[str] = ()) -> None:
        self._statuses = {
            name: CapabilityStatus(name, CapabilityState.DISABLED, "Ainda não ativada.")
            for name in capabilities
        }

    def publish(self, status: CapabilityStatus) -> None:
        if not status.name or not status.name.isidentifier():
            raise ValueError("Nome de capability inválido.")
        self._statuses[status.name] = status

    def status(self, name: str) -> CapabilityStatus:
        return self._statuses.get(
            name, CapabilityStatus(name, CapabilityState.DISABLED, "Capability desconhecida ou não ativada.")
        )

    def snapshot(self) -> tuple[CapabilityStatus, ...]:
        return tuple(self._statuses[name] for name in sorted(self._statuses))
