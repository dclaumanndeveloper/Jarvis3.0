from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.approvals import ApprovalError, ApprovalStore
from jarvis_core.receipts import EffectState, ExecutionReceipt
from jarvis_core.turns import ActionProposal, Turn, TurnStatus


class TurnAndApprovalTests(unittest.TestCase):
    def proposal(self, *, action="open_application"):
        return ActionProposal("desktop", action, {"name": "browser"}, "Abrir o navegador.")

    def test_turn_does_not_treat_text_as_approval(self):
        turn = Turn("abra o navegador")

        self.assertEqual(turn.status, TurnStatus.RECEIVED)

    def test_token_confirms_exact_proposal_once(self):
        store = ApprovalStore()
        proposal = self.proposal()
        approval_id, token = store.issue(proposal)

        authorized = store.confirm(proposal, approval_id, token)

        self.assertEqual(authorized.proposal, proposal)
        with self.assertRaises(ApprovalError):
            store.confirm(proposal, approval_id, token)

    def test_wrong_token_does_not_consume_approval(self):
        store = ApprovalStore()
        proposal = self.proposal()
        approval_id, token = store.issue(proposal)

        with self.assertRaises(ApprovalError):
            store.confirm(proposal, approval_id, "wrong")
        self.assertEqual(store.confirm(proposal, approval_id, token).approval_id, approval_id)

    def test_modified_proposal_requires_new_approval(self):
        store = ApprovalStore()
        proposal = self.proposal()
        approval_id, token = store.issue(proposal)

        with self.assertRaises(ApprovalError):
            store.confirm(self.proposal(action="shutdown"), approval_id, token)
        # A rejected substitution must not silently consume the original consent.
        self.assertEqual(store.confirm(proposal, approval_id, token).approval_id, approval_id)

    def test_confirmed_receipt_requires_evidence(self):
        with self.assertRaises(ValueError):
            ExecutionReceipt(EffectState.CONFIRMED, "Concluído")

        receipt = ExecutionReceipt(EffectState.CONFIRMED, "Concluído", {"state_verified": True})
        self.assertTrue(receipt.learnable)

    def test_receipt_normalizes_valid_state_and_rejects_unknown_state(self):
        receipt = ExecutionReceipt("dispatched", "Solicitado")
        self.assertEqual(receipt.state, EffectState.DISPATCHED)
        with self.assertRaises(ValueError):
            ExecutionReceipt("completed", "Estado inexistente")
