"""Conversa local determinística, deliberadamente sem modelo ou ferramentas."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import uuid4

from .capabilities import CapabilityRegistry


class ConversationRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


@dataclass(frozen=True, slots=True)
class ConversationMessage:
    turn_id: str
    role: ConversationRole
    content: str
    kind: str = "deterministic"
    id: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self) -> None:
        if not isinstance(self.turn_id, str) or not self.turn_id or not isinstance(self.content, str) or not self.content.strip():
            raise ValueError("Mensagem de conversa inválida.")
        if len(self.content) > 10_000 or self.kind != "deterministic":
            raise ValueError("Mensagem de conversa excede o contrato local.")


class DeterministicResponder:
    """Responde a um conjunto pequeno de consultas sem inferência ou efeitos."""

    def __init__(self, capabilities: CapabilityRegistry, *, now: callable | None = None) -> None:
        self._capabilities = capabilities
        self._now = now or datetime.now

    def reply(self, text: str) -> str:
        query = text.casefold().strip()
        if any(word in query for word in ("capability", "capabilities", "status", "diagnóstico", "diagnostico")):
            return f"Estado local: {self._capability_summary()}. {self._availability_note()}"
        if any(word in query for word in ("hora", "horas", "data")):
            return f"Agora é {self._now().strftime('%d/%m/%Y %H:%M')}. {self._availability_note()}"
        if any(word in query for word in ("ajuda", "help")):
            return f"Posso informar status das capabilities, data e hora. {self._availability_note()}"
        if any(query.startswith(word) for word in ("oi", "olá", "ola", "bom dia", "boa tarde", "boa noite")):
            return f"Olá. {self._availability_note()}"
        return f"Recebi sua solicitação. {self._availability_note()}"

    def _capability_summary(self) -> str:
        snapshot = self._capabilities.snapshot()
        if not snapshot:
            return "nenhuma capability foi registrada"
        return ", ".join(f"{item.name}: {item.state}" for item in snapshot)

    def _availability_note(self) -> str:
        return "IA e automações continuam desativadas; nenhuma ação externa foi executada."
