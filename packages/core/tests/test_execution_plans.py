from regression_helpers import FakeMCP, OfflineCase, proposal
from jarvis_core.execution_plans import ExecutionPlans
from jarvis_core.receipts import EffectState


class ExecutionPlansRegressionTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.mcp = FakeMCP()
        self.plans = ExecutionPlans(self.root, self.mcp)

    def create(self):
        draft = self.plans.prepare_creation(
            "Plano", [{"server": "demo", "tool": "echo", "arguments": {"text": "fictício"}}] * 2
        )
        p = proposal("plans", "create", draft)
        self.assertEqual(self.plans(p).state, EffectState.CONFIRMED)
        return p.id

    def test_creation_is_one_use_and_never_starts_a_tool(self):
        draft = self.plans.prepare_creation(
            "Plano", [{"server": "demo", "tool": "echo", "arguments": {"text": "abc"}}]
        )
        p = proposal("plans", "create", draft)
        self.assertFalse(self.plans.path.exists())
        self.assertEqual(self.plans(p).state, EffectState.CONFIRMED)
        self.assertEqual(self.plans(p).state, EffectState.FAILED)
        self.assertEqual(self.mcp.prepared, [])

    def test_stale_revision_and_changed_binding_block_preparation(self):
        identifier = self.create()
        with self.assertRaises(ValueError):
            self.plans.prepare_step(identifier, 0)
        self.mcp.binding["schema"] = "changed"
        with self.assertRaises(ValueError):
            self.plans.prepare_step(identifier, 1)
        self.assertEqual(self.mcp.prepared, [])

    def test_reservation_is_durable_and_cannot_be_repeated(self):
        identifier = self.create()
        reference = self.plans.prepare_step(identifier, 1)["reference"]
        self.plans.reserve(reference, "call-1")
        with self.assertRaises(ValueError):
            self.plans.reserve(reference, "call-1")
        self.plans.finish("call-1", "responded")
        plan = self.plans.snapshot()["plans"][0]
        self.assertEqual(plan["steps"][0]["state"], "responded")
        with self.assertRaises(ValueError):
            self.plans.prepare_step(identifier, plan["revision"])

    def test_restart_makes_running_step_uncertain_and_requires_human_review(self):
        identifier = self.create()
        self.plans.reserve(self.plans.prepare_step(identifier, 1)["reference"], "call-1")
        restarted = ExecutionPlans(self.root, self.mcp)
        restarted.recover()
        plan = restarted.snapshot()["plans"][0]
        self.assertEqual(plan["steps"][0]["state"], "uncertain")
        with self.assertRaises(ValueError):
            restarted.prepare_step(identifier, plan["revision"])
        review = proposal(
            "plans",
            "review",
            {
                "plan_id": identifier,
                "revision": plan["revision"],
                "step_id": plan["steps"][0]["id"],
                "note": "Conferido manualmente no destino fictício",
            },
        )
        self.assertEqual(restarted(review).state, EffectState.CONFIRMED)
        self.assertEqual(restarted.snapshot()["plans"][0]["steps"][1]["state"], "pending")
        self.assertEqual(len(self.mcp.prepared), 1)

    def test_cancel_requests_only_current_call_and_other_project_cannot_resume(self):
        identifier = self.create()
        self.plans.reserve(self.plans.prepare_step(identifier, 1)["reference"], "call-1")
        plan = self.plans.snapshot()["plans"][0]
        self.assertEqual(
            self.plans(
                proposal("plans", "cancel", {"plan_id": identifier, "revision": plan["revision"]})
            ).state,
            EffectState.CONFIRMED,
        )
        self.assertEqual(self.mcp.cancelled, ["call-1"])
        other = ExecutionPlans(self.root / "other", self.mcp)
        self.assertEqual(
            other(proposal("plans", "resume", {"plan_id": identifier, "revision": 1})).state,
            EffectState.FAILED,
        )
