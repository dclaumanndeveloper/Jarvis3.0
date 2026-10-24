from datetime import datetime
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.conversation import DeterministicResponder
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
