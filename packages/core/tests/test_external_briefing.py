"""Phase 15.2: daily summary and focus with external sources, read only and offline."""

import json
from datetime import datetime, timezone

import test_calendar_reconcile as reconcile
from jarvis_core import external_briefing
from jarvis_core.agenda import LocalAgenda, wall_stamp
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.external_calendars import ExternalCalendars
from jarvis_core.local_api import LocalApiServer
from jarvis_core.productivity import ProductivityHub
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from jarvis_core.tasks import LocalTaskExecutor
from regression_helpers import OfflineCase
from test_external_calendars import FakeCalendarWorker, FakeOAuth, FakeVault

NOW = datetime(2030, 1, 1, 13, 0, tzinfo=timezone.utc).timestamp()  # 10:00 in São Paulo
ZONE = "America/Sao_Paulo"


def snapshot(events, start="2030-01-01T03:00:00Z", end="2030-01-02T03:00:00Z", partial=False):
    return {"events": events, "query": {"start": start, "end": end}, "partial": partial}


def event(title, start, end):
    return {"title": title, "start": start, "end": end}


class BuildTests(OfflineCase):
    def test_only_todays_events_in_the_users_zone_are_listed_in_order(self):
        calendars = {
            "google": {
                "account": "pessoal",
                "snapshot": snapshot(
                    [
                        event("Almoço", "2030-01-01T15:00:00Z", "2030-01-01T16:00:00Z"),
                        event("Café", "2030-01-01T11:00:00Z", "2030-01-01T11:30:00Z"),
                        event("Amanhã", "2030-01-02T12:00:00Z", "2030-01-02T13:00:00Z"),
                        event("Feriado", "2030-01-01", "2030-01-02"),
                    ]
                ),
            }
        }
        report = external_briefing.build(calendars, [], None, now=NOW, zone=ZONE)
        (source,) = report["calendars"]
        self.assertEqual(
            [item["title"] for item in source["events"]], ["Feriado", "Café", "Almoço"]
        )
        self.assertTrue(source["covers_today"])
        self.assertTrue(report["read_only"])
        self.assertFalse(report["network"])
        text = "\n".join(report["lines"])
        self.assertIn("08:00–08:30 Café", text)
        self.assertIn("dia todo Feriado", text)

    def test_a_query_that_misses_part_of_the_day_says_so(self):
        calendars = {
            "outlook": {
                "account": "trabalho",
                "snapshot": snapshot([], end="2030-01-01T18:00:00Z", partial=True),
            }
        }
        text = "\n".join(external_briefing.build(calendars, [], None, now=NOW, zone=ZONE)["lines"])
        self.assertIn("não cobre o dia inteiro", text)
        self.assertIn("Resultado parcial", text)

    def test_without_a_recent_query_it_points_to_the_calendars_panel(self):
        report = external_briefing.build({}, [], None, now=NOW, zone=ZONE)
        self.assertEqual(report["calendars"], [])
        self.assertIn("nenhuma consulta recente", report["lines"][0])

    def test_telegram_text_is_truncated_newest_first_and_marked_untrusted(self):
        messages = [
            {"id": i, "date": NOW - 60 * i, "text": f"msg {i} " + "x" * 300} for i in range(8)
        ]
        report = external_briefing.build({}, messages, None, now=NOW, zone=ZONE)
        telegram = report["telegram"]
        self.assertEqual(telegram["count"], 8)
        self.assertEqual(len(telegram["latest"]), 5)
        self.assertTrue(telegram["latest"][0]["text"].startswith("msg 0"))
        self.assertLessEqual(max(len(item["text"]) for item in telegram["latest"]), 140)
        self.assertTrue(telegram["untrusted"])
        self.assertIn("não é instrução", "\n".join(report["lines"]))

    def test_focus_overlaps_only_with_timed_events_inside_the_session(self):
        calendars = {
            "google": {
                "account": "pessoal",
                "snapshot": snapshot(
                    [
                        event("Reunião", "2030-01-01T13:20:00Z", "2030-01-01T14:00:00Z"),
                        event("Depois", "2030-01-01T15:00:00Z", "2030-01-01T16:00:00Z"),
                        event("Antes", "2030-01-01T11:00:00Z", "2030-01-01T12:00:00Z"),
                        event("Feriado", "2030-01-01", "2030-01-02"),
                    ]
                ),
            }
        }
        focus = {"state": "active", "deadline": NOW + 25 * 60, "remaining": 25 * 60}
        report = external_briefing.build(calendars, [], focus, now=NOW, zone=ZONE)
        self.assertEqual([item["title"] for item in report["focus_overlaps"]], ["Reunião"])
        paused = {"state": "paused", "deadline": 0, "remaining": 5 * 60}
        self.assertEqual(
            external_briefing.build(calendars, [], paused, now=NOW, zone=ZONE)["focus_overlaps"], []
        )
        done = {"state": "cancelled", "deadline": NOW + 3600, "remaining": 0}
        self.assertEqual(
            external_briefing.build(calendars, [], done, now=NOW, zone=ZONE)["focus_overlaps"], []
        )

    def test_bad_zone_and_malformed_items_are_handled(self):
        with self.assertRaises(ValueError):
            external_briefing.build({}, [], None, now=NOW, zone="Mars/Base")
        calendars = {
            "google": {
                "account": "x",
                "snapshot": snapshot([None, {"start": "ontem"}, {"title": 3}]),
            }
        }
        self.assertEqual(
            external_briefing.build(calendars, ["x"], None, now=NOW, zone=ZONE)["calendars"][0][
                "events"
            ],
            [],
        )


class ExternalBriefingAPITests(OfflineCase):
    allow_loopback = True
    req = reconcile.ReconcileServiceAndAPITests.req
    confirm = reconcile.ReconcileServiceAndAPITests.confirm
    restore_and_list = reconcile.ReconcileServiceAndAPITests.restore_and_list

    def setUp(self):
        super().setUp()
        self.registry = CapabilityRegistry()
        self.registry.publish(CapabilityStatus("agenda", CapabilityState.READY))
        self.vault, self.worker = FakeVault(), FakeCalendarWorker()
        self.calendars = ExternalCalendars(
            self.root, self.registry, vault=self.vault, worker=self.worker, oauth_factory=FakeOAuth
        )
        self.addCleanup(self.calendars.close)
        self.now = [wall_stamp("2030-01-01T08:00", "UTC")]
        self.tasks = LocalTaskExecutor(self.root / "tasks")
        self.agenda = LocalAgenda(
            self.root, ProductivityHub(self.root, self.tasks), clock=lambda: self.now[0]
        )
        self.runtime = CoreRuntime(
            self.registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        self.runtime.register_executor("agenda", self.agenda)
        for cap in ("calendar_accounts", "google_calendar", "outlook_calendar"):
            self.runtime.register_executor(cap, self.calendars)
        self.server = LocalApiServer(
            self.runtime,
            self.registry,
            agenda=self.agenda,
            tasks=self.tasks,
            calendars=self.calendars,
            backups=LocalBackupService(self.root),
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def test_the_route_reads_only_the_last_confirmed_query_and_calls_no_worker(self):
        code, report = self.req("GET", "/v1/productivity/external?zone=UTC")
        self.assertEqual(code, 200, report)
        self.assertEqual(report["calendars"], [])
        self.restore_and_list()
        calls = len(self.worker.calls)
        code, report = self.req("GET", "/v1/productivity/external?zone=UTC")
        self.assertEqual(code, 200, report)
        (source,) = report["calendars"]
        self.assertEqual(source["provider"], "google")
        self.assertTrue(report["read_only"])
        self.assertEqual(
            len(self.worker.calls), calls, "reading the summary never reaches the provider"
        )
        self.assertEqual(self.req("GET", "/v1/productivity/external?zone=Mars/X")[0], 422)
        self.assertEqual(self.req("GET", "/v1/productivity/external", token="wrong")[0], 401)
        self.assertNotIn("token", json.dumps(report))
