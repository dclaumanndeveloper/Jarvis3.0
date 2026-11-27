"""Tests for on-demand metadata log monitor and reviewed proactive policy."""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvis_core.agenda import LocalAgenda
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.conversation_commands import ConversationCommands
from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.proactive_assistant import ProactiveAssistant
from jarvis_core.productivity import ProductivityHub
from jarvis_core.project_notebook import ProjectNotebook
from jarvis_core.receipts import EffectState, ExecutionReceipt
from jarvis_core.reviewed_agents import ReviewedAgents
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from jarvis_core.tasks import LocalTaskExecutor
from jarvis_core.turns import ActionProposal


class ProactiveAndLogMonitorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.workspace = Path(self.tmp.name) / "proj"
        self.workspace.mkdir(parents=True)
        self.registry = CapabilityRegistry()
        self.store = SQLiteRuntimeStore(self.workspace / "runtime.sqlite3")
        self.runtime = CoreRuntime(self.registry, store=self.store)
        self.notes = LocalNoteExecutor(self.workspace / "notes")
        self.tasks = LocalTaskExecutor(self.workspace / "tasks")
        self.productivity = ProductivityHub(self.workspace, self.tasks)
        self.agenda = LocalAgenda(self.workspace, self.productivity)
        self.notebook = ProjectNotebook(self.workspace)
        self.agents = ReviewedAgents(
            self.workspace, notes=self.notes, tasks=self.tasks, projects=self.notebook
        )
        self.addCleanup(self.agents.close)
        self.registry.publish(CapabilityStatus("notes", CapabilityState.READY))
        self.registry.publish(CapabilityStatus("tasks", CapabilityState.READY))
        self.registry.publish(CapabilityStatus("agenda", CapabilityState.READY))
        self.registry.publish(CapabilityStatus("productivity", CapabilityState.READY))
        self.registry.publish(CapabilityStatus("agents", CapabilityState.READY))
        self.registry.publish(CapabilityStatus("plans", CapabilityState.DEGRADED, "Plano inválido"))
        self.runtime.register_executor("notes", self.notes)
        self.runtime.register_executor("tasks", self.tasks)
        self.runtime.register_executor("productivity", self.productivity)
        self.runtime.register_executor("agents", self.agents)

        self.proactive = ProactiveAssistant(
            self.workspace,
            runtime=self.runtime,
            capabilities=self.registry,
            tasks=self.tasks,
            productivity=self.productivity,
            agenda=self.agenda,
            agents=self.agents,
        )
        self.addCleanup(self.proactive.close)
        self.registry.publish(CapabilityStatus("proactive", CapabilityState.READY))
        self.runtime.register_executor("proactive", self.proactive)

    def test_log_monitor_counts_metadata_without_reading_personal_text(self) -> None:
        secret = "SEGREDO_PESSOAL_DO_USUARIO_NAO_LER_12345"
        self.notes(
            ActionProposal("notes", "create", {"content": secret}, "Nota privada")
        )
        turn = self.runtime.receive(f"Turno privado {secret}")
        req = self.runtime.request_approval(
            turn.id, ActionProposal("notes", "create", {"content": secret}, "Salvar nota")
        )
        self.runtime.confirm_and_execute(req)
        self.runtime.record_scheduled_effect(
            f"Resumo privado {secret}",
            ExecutionReceipt(EffectState.UNCERTAIN, "Timeout simulado", {}),
        )
        self.tasks(
            ActionProposal(
                "tasks",
                "create",
                {"title": f"Tarefa privada {secret}", "due_date": "2020-01-01"},
                "Tarefa atrasada",
            )
        )

        status = self.proactive.status()
        dumped = json.dumps(status, ensure_ascii=False)
        self.assertNotIn(secret, dumped)
        self.assertFalse(status["background_loops"])
        monitor = status["log_monitor"]
        self.assertFalse(monitor["personal_text_read"])
        self.assertEqual(monitor["severity"], "warning")
        self.assertGreaterEqual(monitor["counts"]["events_24h"], 2)
        self.assertGreaterEqual(monitor["counts"]["uncertain_total"], 1)
        self.assertEqual(monitor["counts"]["tasks_overdue"], 1)
        self.assertIn("plans", monitor["counts"]["degraded_capabilities"])
        # No side effects happened while inspecting log monitor and candidates.
        self.assertEqual(len(self.productivity.snapshot()["items"]), 1)  # only overdue task alert
        self.assertEqual(len(self.agents.status()["sessions"]), 0)

    def test_candidates_require_single_use_confirmation_and_block_active_focus(self) -> None:
        self.tasks(
            ActionProposal("tasks", "create", {"title": "Estudar Rust"}, "Nova tarefa")
        )
        rev_focus = self.proactive.prepare(
            "apply_candidate", {"candidate_id": "start_focus_25"}
        )
        receipt = self.proactive(
            ActionProposal(
                "proactive",
                "apply_candidate",
                {"request_id": rev_focus["request_id"], "payload_hash": rev_focus["payload_hash"]},
                rev_focus["summary"],
            )
        )
        self.assertIs(receipt.state, EffectState.CONFIRMED)
        self.assertEqual(self.productivity.snapshot()["focus"]["state"], "active")

        # Single-use: replaying fails without touching productivity.
        replay = self.proactive(
            ActionProposal(
                "proactive",
                "apply_candidate",
                {"request_id": rev_focus["request_id"], "payload_hash": rev_focus["payload_hash"]},
                rev_focus["summary"],
            )
        )
        self.assertIs(replay.state, EffectState.FAILED)

        # Second start_focus_25 candidate is now blocked while focus is active.
        focus_cand = next(
            c for c in self.proactive.status()["candidates"] if c["id"] == "start_focus_25"
        )
        self.assertFalse(focus_cand["eligible"])
        with self.assertRaises(ValueError):
            self.proactive.prepare("apply_candidate", {"candidate_id": "start_focus_25"})

        # Digest and agent triage candidates still execute cleanly after confirmation.
        rev_digest = self.proactive.prepare(
            "apply_candidate", {"candidate_id": "inbox_operational_digest"}
        )
        res_digest = self.proactive(
            ActionProposal(
                "proactive",
                "apply_candidate",
                {
                    "request_id": rev_digest["request_id"],
                    "payload_hash": rev_digest["payload_hash"],
                },
                rev_digest["summary"],
            )
        )
        self.assertIs(res_digest.state, EffectState.CONFIRMED)

        rev_agent = self.proactive.prepare(
            "apply_candidate", {"candidate_id": "agent_daily_triage"}
        )
        res_agent = self.proactive(
            ActionProposal(
                "proactive",
                "apply_candidate",
                {"request_id": rev_agent["request_id"], "payload_hash": rev_agent["payload_hash"]},
                rev_agent["summary"],
            )
        )
        self.assertIs(res_agent.state, EffectState.CONFIRMED)
        sessions = self.agents.status()["sessions"]
        self.assertEqual(len(sessions), 1)
        # Session exists, but none of its steps were auto-executed.
        self.assertTrue(all(step["state"] == "pending" for step in sessions[0]["steps"]))

    def test_pending_review_cap_and_uncertain_exception_without_retry(self) -> None:
        r1 = self.proactive.prepare("apply_candidate", {"candidate_id": "task_review_uncertain"})
        self.proactive.prepare("apply_candidate", {"candidate_id": "inbox_operational_digest"})
        self.proactive.prepare("apply_candidate", {"candidate_id": "start_focus_25"})
        with self.assertRaises(ValueError):
            self.proactive.prepare("apply_candidate", {"candidate_id": "agent_daily_triage"})
        self.proactive.discard({"request_id": r1["request_id"]})
        self.proactive.prepare("apply_candidate", {"candidate_id": "agent_daily_triage"})
        self.proactive.discard()

        class FailingTasks:
            def summary(self):
                return {
                    "open": 0,
                    "overdue": 0,
                    "due_today": 0,
                    "due_next_7_days": 0,
                    "completed": 0,
                }

            def __call__(self, proposal):
                raise RuntimeError("falha de disco após escrita parcial")

        broken = ProactiveAssistant(
            self.workspace,
            tasks=FailingTasks(),
            wall_clock=time.time,
            mono=time.monotonic,
        )
        self.addCleanup(broken.close)
        rev = broken.prepare("apply_candidate", {"candidate_id": "task_review_uncertain"})
        receipt = broken(
            ActionProposal(
                "proactive",
                "apply_candidate",
                {"request_id": rev["request_id"], "payload_hash": rev["payload_hash"]},
                rev["summary"],
            )
        )
        self.assertIs(receipt.state, EffectState.UNCERTAIN)
        # Replaying is rejected (no silent retry).
        retry = broken(
            ActionProposal(
                "proactive",
                "apply_candidate",
                {"request_id": rev["request_id"], "payload_hash": rev["payload_hash"]},
                rev["summary"],
            )
        )
        self.assertIs(retry.state, EffectState.FAILED)

    def test_conversation_commands_expose_readonly_proactive_and_log_monitor(self) -> None:
        commands = ConversationCommands(
            self.workspace,
            self.registry,
            self.notes,
            self.tasks,
            self.agenda,
            agents=self.agents,
            proactive=self.proactive,
        )
        self.assertTrue(commands.recognizes("monitor de logs"))
        self.assertTrue(commands.recognizes("sugestões proativas"))
        outcome = commands.prepare("monitor de logs")
        self.assertEqual(outcome["routing"], "query")
        self.assertIn("Monitor de logs", outcome["message"])
        self.assertIn("sem executar ações", outcome["message"])


if __name__ == "__main__":
    unittest.main()
