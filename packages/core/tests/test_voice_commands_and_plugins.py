"""Offline tests for spoken reminders, timers, and approved-plugin voice commands."""

import unittest
from datetime import datetime, timezone

from jarvis_core.agenda import LocalAgenda
from jarvis_core.conversation_commands import ConversationCommands
from jarvis_core.plugins import PluginCatalog
from jarvis_core.productivity import ProductivityHub
from jarvis_core.receipts import EffectState
from jarvis_core.tasks import LocalTaskExecutor
from regression_helpers import proposal
from test_desktop import registry
from test_plugin_run import source
from test_plugins import PluginCase


class VoiceRemindersAndPluginsTests(PluginCase):
    def setUp(self):
        super().setUp()
        self.calls = []
        self.now = [datetime(2026, 11, 26, 10, 0, tzinfo=timezone.utc).timestamp()]

        def runner(data_dir, name, command, src, arguments, permissions, *, timeout):
            self.calls.append((name, command, arguments))
            return {
                "timed_out": False,
                "seconds": 0.1,
                "exit_code": 0,
                "truncated": False,
                "outcome": {"ok": True, "result": "ok"},
            }

        self.tasks = LocalTaskExecutor(self.data / "proj" / "tasks")
        self.hub = ProductivityHub(self.data / "proj", self.tasks)
        self.agenda = LocalAgenda(self.data / "proj", self.hub, clock=lambda: self.now[0])
        self.catalog = PluginCatalog(self.data, clock=lambda: self.ticks[0], runner=runner)
        self.registry = registry("plugins", "commands", "agenda", "productivity")
        self.commands = ConversationCommands(
            self.root,
            self.registry,
            None,
            None,
            self.agenda,
            clock=lambda: self.now[0],
            plugins=self.catalog,
        )
        self.write("teste", source(["network"], self.root / "x"))
        self.confirm(self.review("approve", "teste"), "approve")

    def _apply(self, outcome):
        review = outcome["review"]
        return self.commands(
            proposal(
                "commands",
                "apply",
                {
                    "request_id": review["request_id"],
                    "payload_hash": review["payload_hash"],
                },
            )
        )

    def test_spoken_reminders_and_timers_produce_proposals_only(self):
        phrases = (
            "criar lembrete beber água daqui a quinze minutos",
            "lembrete para revisar contrato amanhã às nove e meia",
            "me lembre de ligar para Ana em meia hora",
            "criar timer dez minutos",
            "lembrete para reunião importante hoje ao meio-dia",
        )
        for text in phrases:
            self.assertTrue(self.commands.recognizes(text), text)
            outcome = self.commands.prepare(text, zone="America/Sao_Paulo")
            self.assertEqual(outcome["routing"], "proposal", (text, outcome))
            self.assertEqual(outcome["review"]["capability"], "agenda")
            self.commands.discard_all()
        self.assertEqual(self.agenda.snapshot()["items"], [])

        ambiguous = self.commands.prepare(
            "lembrete reunião importante ao meio-dia",
            zone="America/Sao_Paulo",
        )
        self.assertEqual(ambiguous["routing"], "clarification")

        outcome = self.commands.prepare(
            "criar lembrete revisar contrato amanhã às nove e meia",
            zone="America/Sao_Paulo",
        )
        self.assertIn("2026-11-27T09:30", outcome["review"]["data"]["due_iso"])
        receipt = self._apply(outcome)
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertEqual(len(self.agenda.snapshot()["items"]), 1)

    def test_spoken_plugin_inspection_and_reviewed_call(self):
        self.write("pendente", source([], self.root / "y"))
        info = self.commands.prepare("comandos do plugin teste")
        self.assertEqual(info["routing"], "query")
        self.assertIn("eco (texto:str*)", info["message"])
        self.assertIn("soma (a:int*, b:int)", info["message"])

        pending_info = self.commands.prepare("comandos do plugin pendente")
        self.assertEqual(pending_info["routing"], "query")
        self.assertIn("não aprovado", pending_info["message"])

        for phrase, expected_cmd, expected_args in (
            (
                "executar plugin teste comando eco com texto olá mundo",
                "eco",
                {"texto": "olá mundo"},
            ),
            (
                "usar comando soma do plugin teste com a igual a dez e b igual a três",
                "soma",
                {"a": 10, "b": 3},
            ),
            (
                "rodar plugin teste eco com texto oi pessoal",
                "eco",
                {"texto": "oi pessoal"},
            ),
        ):
            self.assertTrue(self.commands.recognizes(phrase), phrase)
            outcome = self.commands.prepare(phrase)
            self.assertEqual(outcome["routing"], "proposal", (phrase, outcome))
            self.assertEqual(outcome["review"]["capability"], "plugins")
            self.assertEqual(outcome["review"]["data"]["command"], expected_cmd)
            self.assertEqual(outcome["review"]["data"]["arguments"], expected_args)
            self.commands.discard_all()
        self.assertEqual(self.calls, [], "speaking plugin commands never runs without click")

        outcome = self.commands.prepare("executar plugin teste comando eco com texto falado")
        self.assertEqual(self.commands.prepare("sim")["routing"], "query")
        self.assertEqual(self.calls, [])
        receipt = self._apply(outcome)
        self.assertEqual(receipt.state, EffectState.DISPATCHED)
        self.assertEqual(self.calls, [("teste", "eco", {"texto": "falado"})])

    def test_unapproved_changed_and_malformed_spoken_plugins_fail_closed(self):
        self.write("novo", source([], self.root / "z"))
        for bad in (
            "executar plugin novo comando eco com texto oi",
            "executar plugin teste comando eco com texto oi; rm -rf",
            "executar plugin teste comando eco com outro oi",
            "executar plugin teste comando eco com texto oi && echo x",
            "executar plugin teste comando soma com a igual a sim e b igual a 2",
        ):
            outcome = self.commands.prepare(bad)
            self.assertEqual(outcome["routing"], "clarification", bad)
            self.assertIn("Nenhuma ação foi executada", outcome["message"])

        # Modifying an approved plugin blocks spoken execution.
        self.write("teste", source(["network"], self.root / "changed"))
        outcome = self.commands.prepare("executar plugin teste comando eco com texto oi")
        self.assertEqual(outcome["routing"], "clarification")
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
