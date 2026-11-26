"""Offline tests for multi-step reviewed agents, caps, uncertainty, and backup."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.conversation_commands import ConversationCommands
from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.project_notebook import ProjectNotebook
from jarvis_core.receipts import EffectState
from jarvis_core.reviewed_agents import ReviewedAgents
from jarvis_core.tasks import LocalTaskExecutor
from jarvis_core.turns import ActionProposal
from regression_helpers import OfflineCase


class ReviewedAgentsTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.now = [1000.0]
        self.mono = [500.0]
        self.notes = LocalNoteExecutor(self.root / "notes")
        self.tasks = LocalTaskExecutor(self.root / "tasks")
        self.projects = ProjectNotebook(self.root)
        self.local_ai = {"enabled": True, "url": "http://127.0.0.1:11434", "model": "qwen2.5:3b"}
        self.agents = ReviewedAgents(
            self.root,
            notes=self.notes,
            tasks=self.tasks,
            projects=self.projects,
            local_ai=self.local_ai,
            clock=lambda: self.now[0],
            mono=lambda: self.mono[0],
        )

    def _confirm(self, action: str, review: dict):
        return self.agents(
            ActionProposal(
                "agents",
                action,
                {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
                "Ação revisada",
            )
        )

    def test_multi_step_plan_requires_per_step_confirmation_and_enforces_caps(self):
        create_review = self.agents.prepare(
            "create_session",
            {
                "title": "Revisão da entrega",
                "goal": "Anotar diagnóstico e abrir tarefa",
                "mode": "project_workflow",
                "max_steps": 2,
                "time_budget_minutes": 10,
                "steps": [
                    {
                        "kind": "checkpoint_note",
                        "title": "Passo 1",
                        "parameters": {"content": "Diagnóstico salvo."},
                    },
                    {
                        "kind": "create_task",
                        "title": "Passo 2",
                        "parameters": {"title": "Executar conferência", "due_date": "2026-11-30"},
                    },
                ],
            },
        )
        self.assertEqual(len(create_review["preview"]["steps"]), 2)
        self.assertEqual(self.notes.list(), ())
        self.assertEqual(self.tasks.list(), ())

        created = self._confirm("create_session", create_review)
        self.assertEqual(created.state, EffectState.CONFIRMED)
        session_id = created.evidence["session_id"]
        # Creating session still executes zero steps.
        self.assertEqual(self.notes.list(), ())
        self.assertEqual(self.tasks.list(), ())

        # Step 2 cannot run before step 1.
        with self.assertRaises(ValueError):
            self.agents.prepare(
                "run_step", {"session_id": session_id, "step_index": 1, "revision": 1}
            )

        step1_review = self.agents.prepare(
            "run_step", {"session_id": session_id, "step_index": 0, "revision": 1}
        )
        step1_receipt = self._confirm("run_step", step1_review)
        self.assertEqual(step1_receipt.state, EffectState.CONFIRMED)
        self.assertEqual(len(self.notes.list()), 1)
        # Step 2 remains pending until separately confirmed.
        self.assertEqual(self.tasks.list(), ())

        # Single-use guard prevents replaying step 1.
        self.assertEqual(self._confirm("run_step", step1_review).state, EffectState.FAILED)

        # Exceeding deadline blocks step 2 cleanly.
        self.now[0] += 700.0
        with self.assertRaises(ValueError):
            self.agents.prepare(
                "run_step", {"session_id": session_id, "step_index": 1, "revision": 3}
            )
        self.now[0] -= 700.0

        step2_review = self.agents.prepare(
            "run_step", {"session_id": session_id, "step_index": 1, "revision": 3}
        )
        self.assertEqual(self._confirm("run_step", step2_review).state, EffectState.CONFIRMED)
        self.assertEqual(len(self.tasks.list()), 1)
        self.assertEqual(self.agents.status()["sessions"][0]["state"], "completed")

    def test_interruption_becomes_uncertain_and_blocks_retry_until_acknowledged(self):
        rev = self.agents.prepare(
            "create_session",
            {
                "title": "Pesquisa multi-etapa",
                "goal": "Investigar erro",
                "mode": "research_multihop",
                "max_steps": 2,
                "time_budget_minutes": 15,
                "steps": [
                    {
                        "kind": "subquestion_analysis",
                        "title": "Sub-pergunta 1",
                        "parameters": {"question": "Qual a causa provável?", "profile_id": ""},
                    },
                    {
                        "kind": "checkpoint_note",
                        "title": "Passo 2",
                        "parameters": {"content": "Resumo"},
                    },
                ],
            },
        )
        sid = self._confirm("create_session", rev).evidence["session_id"]

        run1 = self.agents.prepare(
            "run_step", {"session_id": sid, "step_index": 0, "revision": 1}
        )
        with patch.object(
            ReviewedAgents,
            "_run_model",
            side_effect=RuntimeError("interrupção de socket"),
        ):
            receipt = self._confirm("run_step", run1)
        self.assertEqual(receipt.state, EffectState.UNCERTAIN)

        # Cannot run next step while an uncertain step is unacknowledged.
        with self.assertRaises(ValueError):
            self.agents.prepare("run_step", {"session_id": sid, "step_index": 1, "revision": 3})

        ack = self.agents.prepare(
            "acknowledge_uncertain",
            {
                "session_id": sid,
                "step_index": 0,
                "revision": 3,
                "note": "Conferido manualmente; prosseguir sem repetir etapa.",
            },
        )
        self.assertEqual(self._confirm("acknowledge_uncertain", ack).state, EffectState.CONFIRMED)
        run2 = self.agents.prepare(
            "run_step", {"session_id": sid, "step_index": 1, "revision": 4}
        )
        self.assertEqual(self._confirm("run_step", run2).state, EffectState.CONFIRMED)

    def test_recover_converts_running_step_and_rejects_untrusted_model_draft(self):
        # Simulated crash with running step in persisted JSON -> uncertain on recover().
        bad_draft = self.agents.prepare(
            "draft_plan",
            {"goal": "Executar plugin secreto", "mode": "code_review", "max_steps": 2},
        )
        with patch(
            "jarvis_core.reviewed_agents.OllamaClient.generate",
            return_value=json.dumps(
                {
                    "steps": [
                        {
                            "kind": "plugin_call",
                            "title": "Rodar plugin",
                            "parameters": {"plugin": "evil", "command": "run"},
                        }
                    ]
                }
            ),
        ):
            receipt = self._confirm("draft_plan", bad_draft)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIsNone(self.agents.status()["draft_plan"])

        # Valid AI draft stays only in RAM without modifying notes/tasks/file.
        good_draft = self.agents.prepare(
            "draft_plan",
            {"goal": "Planejar testes", "mode": "code_review", "max_steps": 2},
        )
        with patch(
            "jarvis_core.reviewed_agents.OllamaClient.generate",
            return_value=json.dumps(
                {
                    "steps": [
                        {
                            "kind": "create_task",
                            "title": "Criar tarefa de teste",
                            "parameters": {"title": "Rodar testes locais", "due_date": None},
                        }
                    ]
                }
            ),
        ):
            ok_receipt = self._confirm("draft_plan", good_draft)
        self.assertEqual(ok_receipt.state, EffectState.CONFIRMED)
        self.assertEqual(len(self.agents.status()["draft_plan"]["steps"]), 1)

        # Create real session, mark running on disk, test recover() & backup roundtrip.
        sid = self._confirm(
            "create_session",
            self.agents.prepare(
                "create_session",
                {
                    "title": "Sessão Crash",
                    "goal": "Testar recuperação",
                    "mode": "project_workflow",
                    "max_steps": 1,
                    "time_budget_minutes": 10,
                    "steps": [
                        {
                            "kind": "checkpoint_note",
                            "title": "Salvar marco",
                            "parameters": {"content": "ok"},
                        }
                    ],
                },
            ),
        ).evidence["session_id"]
        data = self.agents.read()
        data["sessions"][0]["steps"][0]["state"] = "running"
        self.agents._write(data)
        self.agents.recover()
        self.assertEqual(self.agents.read()["sessions"][0]["steps"][0]["state"], "uncertain")

        archive = self.root / "agent-backup.zip"
        LocalBackupService(self.root).create(archive)
        restored = Path(self.root / "restored-proj")
        restored.mkdir()
        LocalBackupService(restored).restore(archive)
        restored_agents = ReviewedAgents(restored)
        self.assertEqual(len(restored_agents.read()["sessions"]), 1)
        self.assertEqual(restored_agents.read()["sessions"][0]["id"], sid)

    def test_conversation_read_only_agent_status_never_executes_steps(self):
        reg = CapabilityRegistry()
        reg.publish(CapabilityStatus("agents", CapabilityState.READY, "Pronto"))
        reg.publish(CapabilityStatus("commands", CapabilityState.READY, "Pronto"))
        cmds = ConversationCommands(
            self.root, reg, self.notes, self.tasks, None, agents=self.agents
        )
        self.assertTrue(cmds.recognizes("status dos agentes"))
        outcome = cmds.prepare("status dos agentes")
        self.assertEqual(outcome["routing"], "query")
        self.assertIn("Sessões: 0 ativa(s)", outcome["message"])
        self.assertIn("exige confirmação individual", outcome["message"])


if __name__ == "__main__":
    unittest.main()
