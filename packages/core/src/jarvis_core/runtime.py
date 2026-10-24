"""Caminho mínimo e explícito: turno → proposta → aprovação → recibo."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from .approvals import ApprovalStore
from .capabilities import CapabilityRegistry, CapabilityState
from .receipts import EffectState, ExecutionReceipt
from .turns import ActionProposal, Turn, TurnStatus


class ActionExecutor(Protocol):
    """Adaptador de uma capability que pode produzir efeitos externos."""

    def __call__(self, proposal: ActionProposal) -> ExecutionReceipt: ...


@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    """Material que a UI usa para apresentar e confirmar uma proposta."""

    turn_id: str
    proposal: ActionProposal
    approval_id: str
    token: str = field(repr=False)


class RuntimeError(ValueError):
    """O fluxo solicitado viola o ciclo de vida seguro de um turno."""


class CoreRuntime:
    """Orquestrador pequeno, síncrono e livre de estado global.

    Não interpreta mensagens de modelos, carrega plugins nem escolhe uma
    ferramenta. Adaptadores registram executores concretos e a UI confirma uma
    proposta exata. Exceções do executor são incertas, pois ele pode ter
    produzido um efeito antes de lançar.
    """

    def __init__(self, capabilities: CapabilityRegistry, approvals: ApprovalStore | None = None) -> None:
        self._capabilities = capabilities
        self._approvals = approvals or ApprovalStore()
        self._turns: dict[str, Turn] = {}
        self._executors: dict[str, ActionExecutor] = {}

    def receive(self, text: str) -> Turn:
        turn = Turn(text)
        self._turns[turn.id] = turn
        return turn

    def register_executor(self, capability: str, executor: ActionExecutor) -> None:
        if not isinstance(capability, str) or not capability.isidentifier() or not callable(executor):
            raise ValueError("Executor ou capability inválido.")
        self._executors[capability] = executor

    def request_approval(self, turn_id: str, proposal: ActionProposal) -> ApprovalRequest:
        turn = self._turn(turn_id, TurnStatus.RECEIVED)
        if self._capabilities.status(proposal.capability).state is not CapabilityState.READY:
            raise RuntimeError("A capability solicitada não está pronta.")
        if proposal.capability not in self._executors:
            raise RuntimeError("A capability não possui executor registrado.")
        approval_id, token = self._approvals.issue(proposal)
        self._turns[turn.id] = Turn(turn.text, TurnStatus.AWAITING_APPROVAL, turn.id)
        return ApprovalRequest(turn.id, proposal, approval_id, token)

    def confirm_and_execute(self, request: ApprovalRequest) -> ExecutionReceipt:
        turn = self._turn(request.turn_id, TurnStatus.AWAITING_APPROVAL)
        authorized = self._approvals.confirm(request.proposal, request.approval_id, request.token)
        status = self._capabilities.status(authorized.proposal.capability)
        if status.state is not CapabilityState.READY:
            receipt = ExecutionReceipt(
                EffectState.FAILED,
                "Capability indisponível antes do despacho.",
                {"execution_skipped": True, "capability_state": status.state},
            )
        else:
            receipt = self._dispatch(authorized.proposal)
        self._turns[turn.id] = Turn(turn.text, TurnStatus.RESPONDED, turn.id)
        return receipt

    def turn(self, turn_id: str) -> Turn:
        return self._turns[turn_id]

    def _turn(self, turn_id: str, expected: TurnStatus) -> Turn:
        try:
            turn = self._turns[turn_id]
        except KeyError as exc:
            raise RuntimeError("Turno inexistente.") from exc
        if turn.status is not expected:
            raise RuntimeError("Turno não está no estado esperado.")
        return turn

    def _dispatch(self, proposal: ActionProposal) -> ExecutionReceipt:
        executor = self._executors.get(proposal.capability)
        if executor is None:
            return ExecutionReceipt(
                EffectState.FAILED,
                "Executor indisponível antes do despacho.",
                {"execution_skipped": True},
            )
        try:
            receipt = executor(proposal)
        except Exception:
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "Executor interrompido; verifique possíveis efeitos antes de tentar novamente.",
            )
        if not isinstance(receipt, ExecutionReceipt):
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "Executor retornou um recibo inválido; verifique possíveis efeitos.",
            )
        return receipt
