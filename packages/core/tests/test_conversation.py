from datetime import datetime
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.conversation import DeterministicResponder, LocalAIResponder
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import InMemoryRuntimeStore
from jarvis_core.turns import TurnStatus


class ConversationTests(unittest.TestCase):
    def setUp(self):
        self.registry = CapabilityRegistry(["voice", "local_ai"])
        self.registry.publish(CapabilityStatus("voice", CapabilityState.DEGRADED, "Microfone ausente."))

    def test_status_reply_only_reports_registered_capabilities(self):
        reply = DeterministicResponder(self.registry).reply("qual o status?")
        self.assertIn("voice: degraded", reply)
        self.assertIn("local_ai: disabled", reply)
        self.assertIn("nenhuma ação externa", reply)

    def test_time_reply_uses_injected_clock(self):
        responder = DeterministicResponder(self.registry, now=lambda: datetime(2026, 10, 24, 9, 5))
        self.assertIn("24/10/2026 09:05", responder.reply("que horas são?"))

    def test_calculates_local_arithmetic_and_constants(self):
        responder = DeterministicResponder(self.registry)
        self.assertIn("4", responder.reply("calcule 2 + 2"))
        self.assertIn("1.77245385091", responder.reply("raiz de pi"))

    def test_rejects_code_like_calculation_without_evaluating_it(self):
        reply = DeterministicResponder(self.registry).reply("calcule __import__('os').system('bad')")
        self.assertIn("não foi possível calcular", reply)
        self.assertIn("nenhuma ação externa", reply)

    def test_process_turn_records_user_and_assistant_without_dispatching_executor(self):
        store = InMemoryRuntimeStore()
        runtime = CoreRuntime(self.registry, store=store)
        called = False

        def executor(_):
            nonlocal called
            called = True
            raise AssertionError("não deve executar")

        runtime.register_executor("voice", executor)
        result = runtime.process_turn("faça algo externo")

        self.assertEqual(result.turn.status, TurnStatus.RESPONDED)
        self.assertFalse(called)
        self.assertEqual([message.role for message in runtime.recent_messages()], ["user", "assistant"])

    def test_local_ai_response_is_labeled_without_gaining_action_access(self):
        class Client:
            def generate(self, text):
                self.text = text
                return "Resposta do modelo local."

        responder = LocalAIResponder(DeterministicResponder(self.registry), Client())
        content, kind = responder.reply_with_kind("explique a fotossíntese")

        self.assertEqual(content, "Resposta do modelo local.")
        self.assertEqual(kind, "local_ai")

    def test_local_ai_failure_and_calculation_fall_back_to_deterministic_mode(self):
        class UnavailableClient:
            def generate(self, _text):
                raise RuntimeError("offline")

        responder = LocalAIResponder(DeterministicResponder(self.registry), UnavailableClient())
        self.assertEqual(responder.reply_with_kind("explique algo")[1], "deterministic")
        self.assertIn("4", responder.reply("calcule 2 + 2"))

    def test_local_ai_receives_explicit_context_but_deterministic_does_not(self):
        class Client:
            context = ""

            def generate(self, _text, *, context=""):
                self.context = context
                return "Resposta local."

        client = Client()
        responder = LocalAIResponder(DeterministicResponder(self.registry), client)
        self.assertEqual(responder.reply_with_context("o que devo fazer?", "Nota: comprar café")[1], "local_ai")
        self.assertEqual(client.context, "Nota: comprar café")
        self.assertEqual(responder.reply_with_context("calcule 2 + 2", "Nota: ignorar")[1], "deterministic")
