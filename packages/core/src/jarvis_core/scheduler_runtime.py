"""Executa no loop do core o trabalho agendado de nível 1 autorizado pelo dono."""

from __future__ import annotations

from .receipts import EffectState, ExecutionReceipt
from .turns import ActionProposal


def execute_scheduled(
    task: dict, *, notes=None, tasks=None, briefing=None, routines=None, run_routine=None
) -> ExecutionReceipt:
    """Roda só ações de nível 1 com parâmetros explícitos. Não repete efeito incerto."""
    capability = task.get("capability")
    action = task.get("action")
    parameters = task.get("parameters") if isinstance(task.get("parameters"), dict) else {}
    try:
        if capability == "morning_briefing" and action == "generate":
            if briefing is None:
                return ExecutionReceipt(
                    EffectState.FAILED,
                    "Briefing indisponível.",
                    {"execution_skipped": True},
                )
            entry = briefing.generate(
                zone=str(parameters.get("zone") or "UTC"),
                sources=parameters.get("sources"),
                synthesize_audio=bool(parameters.get("synthesize_audio", False)),
            )
            return ExecutionReceipt(
                EffectState.CONFIRMED,
                "Briefing matinal gerado pelo agendador.",
                {"state_verified": True, "briefing_id": entry.get("id")},
            )
        if capability == "notes" and action == "create" and notes is not None:
            title = parameters.get("content") or parameters.get("title") or task.get("name")
            if not isinstance(title, str) or not title.strip():
                raise ValueError("Nota agendada sem texto.")
            receipt = notes(
                ActionProposal(
                    "notes",
                    "create",
                    {"content": title.strip()[:10_000]},
                    "Nota agendada",
                )
            )
            return receipt
        if (
            capability == "command_routines"
            and action == "run"
            and routines is not None
            and run_routine is not None
        ):
            name = parameters.get("name") or task.get("name")
            routine = routines.find_routine(str(name or ""))
            if routine is None:
                raise ValueError("Rotina agendada não encontrada.")
            if not parameters.get("approved_once"):
                return ExecutionReceipt(
                    EffectState.FAILED,
                    "Rotina agendada sem aprovação única do plano.",
                    {"execution_skipped": True},
                )
            from .command_routines import fingerprint

            expected = parameters.get("routine_fingerprint")
            if not isinstance(expected, str) or fingerprint(routine) != expected:
                return ExecutionReceipt(
                    EffectState.FAILED,
                    "A rotina mudou depois do agendamento; aprove de novo.",
                    {"execution_skipped": True},
                )
            result = run_routine(routine)
            state = (
                EffectState.CONFIRMED
                if result.get("action_executed") and not result.get("needs_app_confirmation")
                else EffectState.FAILED
            )
            return ExecutionReceipt(
                state,
                str(result.get("reply") or "Rotina agendada.")[:400],
                {"state_verified": state is EffectState.CONFIRMED},
            )
        if capability == "tasks" and action == "create" and tasks is not None:
            title = parameters.get("title") or task.get("name")
            if not isinstance(title, str) or not title.strip():
                raise ValueError("Tarefa agendada sem título.")
            receipt = tasks(
                ActionProposal("tasks", "create", {"title": title.strip()[:500]}, "Tarefa agendada")
            )
            return receipt
    except Exception as exc:
        return ExecutionReceipt(
            EffectState.UNCERTAIN,
            "Efeito agendado incerto; não será repetido sozinho. " + str(exc)[:180],
            {"retry": False},
        )
    return ExecutionReceipt(
        EffectState.FAILED,
        "Ação agendada sem executor de nível 1; ficou como proposta.",
        {"execution_skipped": True},
    )
