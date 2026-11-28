"""Phase 15.5: background sync is opt-in, read only, bounded by deadline and reads, and stops."""

from jarvis_core.calendar_background import plan
from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.external_calendars import ExternalCalendars
from regression_helpers import OfflineCase, proposal
from test_calendar_providers import connection
from test_calendar_sync import SyncHTTP, google_item
from test_external_calendars import FakeCalendarWorker, FakeOAuth, FakeVault

PLAN = {"days": 7, "interval_minutes": 30, "hours": 2, "max_reads": 3}
NOW = 1_893_456_000  # 2030-01-01T00:00:00Z


class PlanTests(OfflineCase):
    def test_limits_are_enforced_and_the_window_is_fixed_when_armed(self):
        values = plan(PLAN, NOW + 125)
        self.assertEqual(
            values["query"], {"start": "2030-01-01T00:00:00Z", "end": "2030-01-08T00:00:00Z"}
        )
        for key, bad in (
            ("days", 15),
            ("interval_minutes", 5),
            ("hours", 73),
            ("max_reads", 0),
            ("days", True),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                plan({**PLAN, key: bad}, NOW)


class BackgroundTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.vault, self.worker = FakeVault(), FakeCalendarWorker()
        self.worker.http = {provider: SyncHTTP(provider) for provider in ("google", "outlook")}
        self.http = self.worker.http["google"]
        self.http.pages = [[google_item("a", "2030-01-02T09:00:00Z")]]
        self.service = ExternalCalendars(
            self.root,
            CapabilityRegistry(),
            vault=self.vault,
            worker=self.worker,
            oauth_factory=FakeOAuth,
        )
        self.addCleanup(self.service.close)
        self.clock = [1000.0]
        self.service._background_clock = lambda: self.clock[0]
        self.service._background_wall = lambda: NOW
        self.vault.items["google"] = connection("google", writable=False)
        self.confirm(self.service.prepare("google", "restore", {}))
        self.join(self.service)

    def confirm(self, review):
        sealed = {key: review[key] for key in ("request_id", "payload_hash")}
        return self.service(proposal(self.service.capability(sealed), "apply", sealed))

    def sync_calls(self):
        return [call for call in self.worker.calls if call.get("action") == "sync"]

    def tick(self):
        self.service.tick_background()
        if self.service._thread is not None:
            self.join(self.service)

    def arm(self, **changes):
        before = len(self.sync_calls())
        review = self.service.prepare("google", "auto_sync", {**PLAN, **changes})
        sealed = {key: review[key] for key in ("request_id", "payload_hash")}
        self.assertIn("SEGUNDO PLANO", self.service.summary(sealed))
        receipt = self.confirm(review)
        self.assertEqual(len(self.sync_calls()), before, "reviewing and arming read nothing")
        self.assertEqual(receipt.state.value, "confirmed")
        return review

    def test_nothing_runs_before_the_opt_in_and_confirming_touches_no_network(self):
        self.tick()
        self.assertEqual(self.sync_calls(), [])
        self.arm()
        self.assertEqual(self.sync_calls(), [], "arming is not a read")
        self.assertIsNotNone(self.service.status()["accounts"]["google"]["background"])

    def test_reads_follow_the_interval_go_incremental_and_stop_at_the_ceiling(self):
        self.arm()
        self.tick()
        self.assertEqual(len(self.sync_calls()), 1)
        self.assertFalse(self.sync_calls()[0]["incremental"])
        self.tick()
        self.assertEqual(len(self.sync_calls()), 1, "the interval is respected")
        self.clock[0] += 30 * 60
        self.tick()
        self.assertTrue(self.sync_calls()[-1]["incremental"])
        self.clock[0] += 30 * 60
        self.tick()
        self.assertEqual(len(self.sync_calls()), 3)
        self.clock[0] += 30 * 60
        self.tick()
        self.assertEqual(len(self.sync_calls()), 3)
        self.assertIsNone(self.service.status()["accounts"]["google"]["background"])
        self.assertEqual(
            [item["action"] for item in self.service.journal()["operations"].values()],
            ["restore"],
            "background reads are not journaled operations",
        )
        snapshot = self.service.status()["accounts"]["google"]["snapshot"]
        self.assertEqual([item["id"] for item in snapshot["events"]], ["a"])

    def test_the_deadline_stops_it(self):
        self.arm(hours=1, max_reads=48)
        self.tick()
        self.clock[0] += 3600
        self.tick()
        self.assertEqual(len(self.sync_calls()), 1)
        self.assertIsNone(self.service.status()["accounts"]["google"]["background"])

    def test_a_failure_stops_it_without_retry_and_stopping_needs_no_confirmation(self):
        self.arm(max_reads=48)
        self.http.list_code = 200
        self.http.pages = []  # malformed provider answer: IndexError inside the fake
        self.tick()
        self.assertIsNone(self.service.status()["accounts"]["google"]["background"])
        self.clock[0] += 3600
        self.tick()
        self.assertEqual(len(self.sync_calls()), 1, "never retried")
        self.http.pages = [[google_item("a")]]
        self.arm()
        self.assertTrue(self.service.stop_background("google"))
        self.tick()
        self.assertEqual(len(self.sync_calls()), 1)
        self.assertFalse(self.service.stop_background("google"))

    def test_disconnecting_or_discarding_disarms(self):
        self.arm()
        self.service.discard()
        self.assertIsNone(self.service.status()["accounts"]["google"]["background"])
        self.tick()
        self.assertEqual(self.sync_calls(), [])

    def test_a_secondary_calendar_is_refused(self):
        with self.assertRaisesRegex(ValueError, "principal"):
            self.service.prepare(
                "google", "auto_sync", {**PLAN, "calendar": "x@group.calendar.google.com"}
            )
