"""Caminho mínimo e explícito: turno → proposta → aprovação → recibo."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Protocol

from .approvals import ApprovalStore
from .capabilities import CapabilityRegistry, CapabilityState
from .conversation import ConversationMessage, ConversationRole, DeterministicResponder
from .latency import LatencyRecorder
from .receipts import EffectState, ExecutionReceipt
from .turns import ActionProposal, Turn, TurnStatus
from .storage import InMemoryRuntimeStore, RuntimeStore
from .storage import AuditEntry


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


@dataclass(frozen=True, slots=True)
class ConversationResult:
    turn: Turn
    response: ConversationMessage


class RuntimeError(ValueError):
    """O fluxo solicitado viola o ciclo de vida seguro de um turno."""


class CoreRuntime:
    """Orquestrador pequeno, síncrono e livre de estado global.

    Não interpreta mensagens de modelos, carrega plugins nem escolhe uma
    ferramenta. Adaptadores registram executores concretos e a UI confirma uma
    proposta exata. Exceções do executor são incertas, pois ele pode ter
    produzido um efeito antes de lançar.
    """

    def __init__(
        self, capabilities: CapabilityRegistry, approvals: ApprovalStore | None = None, store: RuntimeStore | None = None,
        responder: DeterministicResponder | None = None,
    ) -> None:
        self._capabilities = capabilities
        self._approvals = approvals or ApprovalStore()
        self._store = store or InMemoryRuntimeStore()
        self._responder = responder or DeterministicResponder(capabilities)
        # Tokens are intentionally memory-only. A restarted runtime must not
        # revive prior consent even if its audit history remains available.
        self._store.invalidate_pending_approvals()
        self._turns: dict[str, Turn] = {}
        self._executors: dict[str, ActionExecutor] = {}
        self._latency = LatencyRecorder()

    def receive(self, text: str) -> Turn:
        turn = Turn(text)
        self._turns[turn.id] = turn
        self._store.save_turn(turn)
        return turn

    def process_turn(self, text: str, *, context: str = "") -> ConversationResult:
        if not isinstance(context, str) or len(context) > 6_000:
            raise ValueError("Contexto de conversa inválido.")
        turn = self.receive(text)
        content, kind = self._responder.reply_with_context(turn.text, context)
        if context and kind == "local_ai":
            kind = "local_ai_context"
        response = ConversationMessage(turn.id, ConversationRole.ASSISTANT, content, kind)
        messages = (ConversationMessage(turn.id, ConversationRole.USER, turn.text), response)
        responded = Turn(turn.text, TurnStatus.RESPONDED, turn.id)
        self._store.complete_conversation(responded, messages)
        self._turns[turn.id] = responded
        return ConversationResult(responded, response)

    def recent_messages(self, limit: int = 100) -> tuple[ConversationMessage, ...]:
        return self._store.recent_messages(limit)

    def process_local_reply(self, text: str, content: str, *, kind: str = "deterministic") -> ConversationResult:
        """Record supplied text without invoking a model or the command router."""
        turn = self.receive(text)
        response = ConversationMessage(turn.id, ConversationRole.ASSISTANT, content, kind)
        responded = Turn(turn.text, TurnStatus.RESPONDED, turn.id)
        self._store.complete_conversation(responded, (ConversationMessage(turn.id, ConversationRole.USER, turn.text), response))
        self._turns[turn.id] = responded
        return ConversationResult(responded, response)

    def command_feedback(self, turn_id: str, receipt: ExecutionReceipt) -> None:
        self._turn(turn_id, TurnStatus.RESPONDED)
        labels = {EffectState.CONFIRMED: "confirmado", EffectState.DISPATCHED: "iniciado, ainda não confirmado", EffectState.FAILED: "não concluído", EffectState.UNCERTAIN: "incerto — confira os dados antes de repetir"}
        self._store.append_message(ConversationMessage(turn_id, ConversationRole.ASSISTANT, f"Resultado do comando local — {labels[receipt.state]}: {receipt.message}"))

    def cancel_request(self, request: ApprovalRequest, *, expired: bool = False) -> ExecutionReceipt:
        turn = self._turn(request.turn_id, TurnStatus.AWAITING_APPROVAL)
        self._approvals.revoke(request.approval_id)
        self._store.invalidate_approval(request.approval_id)
        cancelled = Turn(turn.text, TurnStatus.CANCELLED, turn.id)
        self._turns[turn.id] = cancelled
        receipt = ExecutionReceipt(EffectState.FAILED, "Proposta expirada; nenhuma ação executada." if expired else "Proposta descartada; nenhuma ação executada.", {"execution_skipped": True})
        self._store.complete_turn(cancelled, receipt)
        return receipt

    def recent_activity(self, limit: int = 100) -> tuple[AuditEntry, ...]:
        return self._store.recent_activity(limit)

    def self_report(self, days: int, zone_name: str, now=None) -> dict:
        """What the program can say about its own recent operation; read-only, on request, never stored."""
        from datetime import datetime, timedelta, timezone

        from . import self_report

        days, zone = self_report.window(days), self_report.zone_of(zone_name)
        now = now or datetime.now(timezone.utc)
        rows = self._store.activity_rows((now - timedelta(days=days)).isoformat())
        result = self_report.report(rows, now, days, zone)
        result["latency"] = self._latency.report()
        return result

    def usage_insights(self, days: int, zone_name: str, now=None) -> dict:
        """Read-only patterns from the local audit; computed on request, never stored or acted on."""
        from datetime import datetime, timedelta, timezone

        from . import usage_insights

        days, zone = usage_insights.window(days), usage_insights.zone_of(zone_name)
        now = now or datetime.now(timezone.utc)
        rows = self._store.activity_rows((now - timedelta(days=days)).isoformat())
        return usage_insights.report(rows, now, days, zone)

    def execution_history(
        self, days: int, zone_name: str, *, state: str = "all", origin: str = "all",
        include_skipped: bool = False, limit: int = 100, now=None,
    ) -> dict:
        """One read-only list of every recorded execution attempt; computed on request, never stored."""
        from datetime import datetime, timedelta, timezone

        from . import execution_history

        execution_history.validate(days, state, origin, include_skipped, limit)
        zone = execution_history.zone(zone_name)
        now = now or datetime.now(timezone.utc)
        rows = self._store.execution_history((now - timedelta(days=days)).isoformat(), 500)
        return execution_history.report(
            rows, now, days, zone, state=state, origin=origin, include_skipped=include_skipped, limit=limit
        )

    def set_responder(self, responder) -> None:
        self._responder = responder

    def record_scheduled_effect(self, summary: str, receipt: ExecutionReceipt) -> None:
        turn = self.receive(summary)
        self._store.complete_turn(Turn(turn.text, TurnStatus.RESPONDED, turn.id), receipt)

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
        self._store.save_turn(self._turns[turn.id])
        self._store.record_approval(approval_id, turn.id, proposal)
        return ApprovalRequest(turn.id, proposal, approval_id, token)

    def confirm_and_execute(self, request: ApprovalRequest) -> ExecutionReceipt:
        turn = self._turn(request.turn_id, TurnStatus.AWAITING_APPROVAL)
        authorized = self._approvals.confirm(request.proposal, request.approval_id, request.token)
        self._store.consume_approval(authorized.approval_id)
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
        self._store.complete_turn(self._turns[turn.id], receipt)
        return receipt

    def turn(self, turn_id: str) -> Turn:
        turn = self._turns.get(turn_id) or self._store.get_turn(turn_id)
        if turn is None:
            raise RuntimeError("Turno inexistente.")
        self._turns[turn.id] = turn
        return turn

    def _turn(self, turn_id: str, expected: TurnStatus) -> Turn:
        turn = self.turn(turn_id)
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
        started = time.perf_counter()
        try:
            receipt = executor(proposal)
        except Exception:
            self._latency.record(proposal.capability, proposal.action, time.perf_counter() - started, "uncertain")
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "Executor interrompido; verifique possíveis efeitos antes de tentar novamente.",
            )
        elapsed = time.perf_counter() - started
        if not isinstance(receipt, ExecutionReceipt):
            self._latency.record(proposal.capability, proposal.action, elapsed, "uncertain")
            return ExecutionReceipt(
                EffectState.UNCERTAIN,
                "Executor retornou um recibo inválido; verifique possíveis efeitos.",
            )
        self._latency.record(proposal.capability, proposal.action, elapsed, receipt.state)
        return receipt
