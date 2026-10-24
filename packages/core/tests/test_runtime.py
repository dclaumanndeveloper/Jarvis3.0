from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.receipts import EffectState, ExecutionReceipt
from jarvis_core.runtime import CoreRuntime, RuntimeError
from jarvis_core.turns import ActionProposal, TurnStatus


class CoreRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.registry = CapabilityRegistry(["demo"])
        self.registry.publish(CapabilityStatus("demo", CapabilityState.READY))
        self.runtime = CoreRuntime(self.registry)
        self.proposal = ActionProposal("demo", "run", {"value": 1}, "Executar demonstração.")

    def test_executor_runs_only_after_exact_approval(self):
        calls = []

        def execute(proposal):
            calls.append(proposal)
            return ExecutionReceipt(EffectState.CONFIRMED, "Executado.", {"state_verified": True})

        self.runtime.register_executor("demo", execute)
        turn = self.runtime.receive("execute a demonstração")
        request = self.runtime.request_approval(turn.id, self.proposal)

        self.assertEqual(calls, [])
        receipt = self.runtime.confirm_and_execute(request)

        self.assertEqual(calls, [self.proposal])
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertEqual(self.runtime.turn(turn.id).status, TurnStatus.RESPONDED)

    def test_disabled_capability_cannot_issue_approval(self):
        self.registry.publish(CapabilityStatus("demo", CapabilityState.DISABLED))
        self.runtime.register_executor("demo", lambda _: ExecutionReceipt(EffectState.DISPATCHED, "Enviado."))

        with self.assertRaises(RuntimeError):
            self.runtime.request_approval(self.runtime.receive("execute").id, self.proposal)

    def test_capability_lost_after_approval_skips_execution(self):
        calls = []
        self.runtime.register_executor("demo", lambda proposal: calls.append(proposal))
        turn = self.runtime.receive("execute")
        request = self.runtime.request_approval(turn.id, self.proposal)
        self.registry.publish(CapabilityStatus("demo", CapabilityState.FAILED, "Worker indisponível."))

        receipt = self.runtime.confirm_and_execute(request)

        self.assertEqual(calls, [])
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertFalse(receipt.learnable)

    def test_executor_exception_is_uncertain_and_not_retried(self):
        calls = []

        def execute(_):
            calls.append(True)
            raise OSError("worker encerrou")

        self.runtime.register_executor("demo", execute)
        request = self.runtime.request_approval(self.runtime.receive("execute").id, self.proposal)

        receipt = self.runtime.confirm_and_execute(request)

        self.assertEqual(calls, [True])
        self.assertEqual(receipt.state, EffectState.UNCERTAIN)

    def test_approval_request_cannot_be_replayed(self):
        self.runtime.register_executor("demo", lambda _: ExecutionReceipt(EffectState.DISPATCHED, "Enviado."))
        request = self.runtime.request_approval(self.runtime.receive("execute").id, self.proposal)
        self.runtime.confirm_and_execute(request)

        with self.assertRaises(RuntimeError):
            self.runtime.confirm_and_execute(request)
