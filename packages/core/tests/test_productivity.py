from unittest.mock import patch

from regression_helpers import OfflineCase, proposal
from jarvis_core.productivity import ProductivityHub
from jarvis_core.receipts import EffectState
from jarvis_core.tasks import LocalTaskExecutor


class ProductivityRegressionTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.tasks = LocalTaskExecutor(self.root / "tasks")
        self.hub = ProductivityHub(self.root, self.tasks)

    def execute(self, action, parameters=None):
        receipt = self.hub(proposal("productivity", action, parameters))
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)

    def test_pause_restart_resume_preserves_remaining_time(self):
        with patch("jarvis_core.productivity.time.time", return_value=1000):
            self.execute("focus_start", {"minutes": 1})
        with patch("jarvis_core.productivity.time.time", return_value=1020):
            self.execute("focus_pause")
        restarted = ProductivityHub(self.root, self.tasks)
        with patch("jarvis_core.productivity.time.time", return_value=2000):
            self.assertEqual(restarted.snapshot()["focus"]["remaining"], 40)
            self.assertEqual(
                restarted(proposal("productivity", "focus_resume")).state, EffectState.CONFIRMED
            )
        with patch("jarvis_core.productivity.time.time", return_value=2041):
            self.assertEqual(restarted.snapshot()["focus"]["state"], "completed")

    def test_snooze_resolve_reopen_and_project_isolation(self):
        item = proposal("productivity", "inbox_add", {"title": "Revisar", "body": "Fictício"})
        self.assertEqual(self.hub(item).state, EffectState.CONFIRMED)
        with patch("jarvis_core.productivity.time.time", return_value=1000):
            self.execute("inbox_snooze", {"item_id": item.id, "minutes": 15})
            self.assertFalse(self.hub.snapshot()["items"][0]["visible"])
        with patch("jarvis_core.productivity.time.time", return_value=1901):
            self.assertTrue(self.hub.snapshot()["items"][0]["visible"])
        self.execute("inbox_resolve", {"item_id": item.id})
        self.assertFalse(self.hub.snapshot()["items"][0]["visible"])
        self.execute("inbox_reopen", {"item_id": item.id})
        self.assertTrue(self.hub.snapshot()["items"][0]["visible"])
        other = ProductivityHub(
            self.root / "other", LocalTaskExecutor(self.root / "other" / "tasks")
        )
        self.assertEqual(other.snapshot()["items"], [])

    def test_invalid_transition_never_rewrites_state(self):
        self.execute("focus_start", {"minutes": 1})
        previous = self.hub.path.read_bytes()
        self.assertEqual(
            self.hub(proposal("productivity", "focus_resume")).state, EffectState.FAILED
        )
        self.assertEqual(self.hub.path.read_bytes(), previous)
