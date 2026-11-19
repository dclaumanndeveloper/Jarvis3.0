from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from jarvis_core import usage_insights as ui
from jarvis_core.storage import ActivityRow, InMemoryRuntimeStore, StorageError
from jarvis_core.turns import ActionProposal
from regression_helpers import OfflineCase

UTC = timezone.utc
NOW = datetime(2030, 3, 20, 12, 0, tzinfo=UTC)  # a Wednesday
SP = ZoneInfo("America/Sao_Paulo")


def row(key, when, state="consumed", outcome="confirmed"):
    capability, action = key.split(":")
    return ActivityRow(capability, action, state, outcome, when.isoformat())


def daily(key, hour, days, **kwargs):
    return [row(key, (NOW - timedelta(days=day)).replace(hour=hour, minute=5), **kwargs) for day in days]


class ReportTests(OfflineCase):
    def report(self, rows, days=30, zone=UTC):
        return ui.report(sorted(rows, key=lambda item: item.occurred_at), NOW, days, zone)

    def test_a_routine_needs_three_different_days_near_the_same_hour(self):
        result = self.report(daily("tasks:create", 8, [1, 2, 3, 4]))
        routine = result["insights"]["routines"][0]
        self.assertIn("criar tarefa", routine["title"].lower())
        self.assertIn("08h", routine["title"])
        self.assertIn("4 dias diferentes", routine["title"])
        self.assertIn("só um lembrete", routine["suggestion"])
        self.assertEqual(self.report(daily("tasks:create", 8, [1, 2]))["insights"]["routines"], [])
        scattered = [row("notes:create", (NOW - timedelta(days=d)).replace(hour=h)) for d, h in ((1, 2), (2, 9), (3, 15), (4, 21))]
        self.assertEqual(self.report(scattered)["insights"]["routines"], [])

    def test_the_hour_is_the_users_time_zone_not_utc(self):
        result = self.report(daily("tasks:create", 11, [1, 2, 3]), zone=SP)  # 11 UTC is 08 in São Paulo
        self.assertIn("08h", result["insights"]["routines"][0]["title"])
        self.assertEqual(result["window"]["zone"], "America/Sao_Paulo")

    def test_a_weekday_habit_is_found_when_the_hour_varies(self):
        sundays = [NOW - timedelta(days=3 + 7 * week) for week in range(4)]  # Sundays
        rows = [row("notes:create", moment.replace(hour=hour)) for moment, hour in zip(sundays, (2, 9, 15, 21), strict=True)]
        title = self.report(rows)["insights"]["routines"][0]["title"]
        self.assertIn("aos domingos", title)
        self.assertIn("4 semanas", title)

    def test_sequences_need_three_repeats_within_ten_minutes(self):
        rows = []
        for day in (1, 2, 3):
            start = (NOW - timedelta(days=day)).replace(hour=9, minute=0)
            rows += [row("notes:create", start), row("tasks:create", start + timedelta(minutes=4))]
        sequence = self.report(rows)["insights"]["sequences"][0]
        self.assertIn("Depois de criar nota", sequence["title"])
        self.assertIn("3 vezes", sequence["title"])
        self.assertIn("revisão e confirmação", sequence["suggestion"])
        slow = []
        for day in (1, 2, 3):
            start = (NOW - timedelta(days=day)).replace(hour=9, minute=0)
            slow += [row("notes:create", start), row("tasks:create", start + timedelta(minutes=40))]
        self.assertEqual(self.report(slow)["insights"]["sequences"], [])

    def test_friction_counts_failed_and_uncertain_results(self):
        rows = daily("geo:refresh", 10, [1, 2, 3, 4, 5], outcome="failed")[:3] + daily("geo:refresh", 14, [1, 2], outcome="uncertain")
        friction = self.report(rows)["insights"]["friction"][0]
        self.assertIn("Olho de Deus", friction["title"])
        self.assertIn("5 de 5", friction["title"])
        self.assertEqual(self.report(daily("geo:refresh", 10, [1, 2, 3, 4], outcome="confirmed"))["insights"]["friction"], [])
        self.assertEqual(self.report(daily("geo:refresh", 10, [1, 2], outcome="failed"))["insights"]["friction"], [], "needs three attempts")

    def test_abandoned_reviews_are_counted_without_ever_being_a_success(self):
        rows = daily("developer:run_tests", 10, [1, 2, 3, 4], state="invalidated", outcome=None) + daily("developer:run_tests", 15, [1])
        abandoned = self.report(rows)["insights"]["abandoned"][0]
        self.assertIn("4 de 5", abandoned["title"])
        self.assertEqual(self.report(daily("notes:create", 8, [1, 2, 3], state="issued", outcome=None))["top"], [], "pending is not use")

    def test_only_the_window_counts_and_bad_rows_are_ignored(self):
        old = daily("tasks:create", 8, [40, 41, 42, 43])
        bad = [ActivityRow("x", "y", "consumed", "confirmed", "não é data"), ActivityRow("x", "y", "consumed", "confirmed", (NOW + timedelta(days=2)).isoformat())]
        result = self.report(old + bad)
        self.assertEqual((result["window"]["confirmed_events"], result["top"], result["enough_data"]), (0, [], False))
        self.assertEqual(self.report(old, days=60)["window"]["confirmed_events"], 4)

    def test_naive_times_are_read_as_utc_and_top_is_sorted_and_capped(self):
        naive = ActivityRow("notes", "create", "consumed", "confirmed", (NOW - timedelta(days=1)).replace(tzinfo=None).isoformat())
        self.assertEqual(self.report([naive])["window"]["confirmed_events"], 1)
        rows = []
        for index in range(12):
            rows += daily(f"cap{index}:act", 8, range(1, index + 2))
        top = self.report(rows)["top"]
        self.assertEqual(len(top), 8)
        self.assertEqual([item["count"] for item in top], sorted((item["count"] for item in top), reverse=True))

    def test_output_is_bounded_and_carries_only_labels_never_text(self):
        rows = []
        for index in range(12):
            rows += daily(f"c{index}:a", 8 + index % 12, [1, 2, 3, 4])
        result = self.report(rows)
        self.assertTrue(all(len(items) <= ui.MAX_PER_KIND for items in result["insights"].values()))
        self.assertIn("nunca o texto", result["how"])
        self.assertIn("não executam nem autorizam nada", result["how"])
        hostile = self.report(daily("evil\x00<script>:a b", 8, [1, 2, 3]))
        self.assertNotIn("<", str(hostile["insights"]))
        self.assertNotIn("\x00", str(hostile))
        self.assertNotIn("<", str(self.report(daily("evil\x00<script>:a b", 8, [1, 2, 3]))["top"]))

    def test_arguments_are_validated(self):
        for days in (0, 6, 91, "30", 30.0, None, True):
            with self.assertRaises(ui.InsightsError, msg=str(days)):
                ui.window(days)
        self.assertEqual(ui.window(30), 30)
        for name in ("", "Mars/Olympus", "../x", None, 5, "x" * 65):
            with self.assertRaises(ui.InsightsError, msg=str(name)):
                ui.zone_of(name)
        self.assertEqual(str(ui.zone_of("UTC")), "UTC")


class StoreTests(OfflineCase):
    def test_the_in_memory_store_joins_approvals_with_their_receipts_and_filters_by_time(self):
        from jarvis_core.turns import ActionProposal
        from jarvis_core.receipts import EffectState, ExecutionReceipt

        store = InMemoryRuntimeStore()
        store.record_approval("a1", "t1", ActionProposal("notes", "create", {}, "x"))
        store.consume_approval("a1")
        store.receipts["t1"] = [ExecutionReceipt(EffectState.CONFIRMED, "ok", {"state_verified": True})]
        store.record_approval("a2", "t2", ActionProposal("tasks", "create", {}, "y"))
        rows = store.activity_rows("2000-01-01T00:00:00+00:00")
        self.assertEqual(
            [(r.capability, r.action, r.approval_state, r.outcome) for r in rows],
            [("notes", "create", "consumed", "confirmed"), ("tasks", "create", "issued", None)],
        )
        self.assertEqual(store.activity_rows("2999-01-01T00:00:00+00:00"), ())
        with self.assertRaises(StorageError):
            store.activity_rows("2000-01-01", 0)


class SQLiteAndAPITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        import json
        from urllib.error import HTTPError
        from urllib.request import Request, urlopen

        from jarvis_core.backups import LocalBackupService
        from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
        from jarvis_core.local_api import LocalApiServer
        from jarvis_core.notes import LocalNoteExecutor
        from jarvis_core.runtime import CoreRuntime
        from jarvis_core.storage import SQLiteRuntimeStore

        self.json, self.HTTPError, self.Request, self.urlopen = json, HTTPError, Request, urlopen
        self.registry = CapabilityRegistry()
        self.registry.publish(CapabilityStatus("notes", CapabilityState.READY))
        self.runtime = CoreRuntime(self.registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3"))
        self.runtime.register_executor("notes", LocalNoteExecutor(self.root / "notes"))
        self.server = LocalApiServer(self.runtime, self.registry, backups=LocalBackupService(self.root))
        self.server.start()
        self.addCleanup(self.server.stop)

    def get(self, query="", token=True):
        headers = {"Authorization": "Bearer " + self.server.token} if token else {}
        try:
            with self.urlopen(self.Request(self.server.url + "/v1/insights" + query, headers=headers), timeout=5) as response:
                return response.status, self.json.load(response)
        except self.HTTPError as error:
            with error:
                return error.code, self.json.load(error)

    def confirm_notes(self, count):
        for index in range(count):
            turn = self.runtime.receive("anotar")
            request = self.runtime.request_approval(turn.id, ActionProposal("notes", "create", {"content": f"nota privada {index}"}, "criar nota"))
            self.runtime.confirm_and_execute(request)

    def test_real_sqlite_rows_reach_the_report_with_outcomes_and_no_text(self):
        self.confirm_notes(3)
        code, report = self.get("?days=7&zone=America/Sao_Paulo")
        self.assertEqual(code, 200, report)
        self.assertEqual(report["window"]["confirmed_events"], 3)
        self.assertEqual((report["top"][0]["key"], report["top"][0]["count"], report["top"][0]["confirmed"]), ("notes:create", 3, 3))
        self.assertNotIn("nota privada", self.json.dumps(report))
        self.assertTrue(report["enough_data"])
        self.assertEqual(self.get()[1]["window"]["days"], 30)

    def test_bad_arguments_and_missing_auth_are_refused(self):
        for query in ("?days=3", "?days=500", "?days=abc", "?zone=Mars/Olympus", "?zone=" + "x" * 80):
            self.assertEqual(self.get(query)[0], 422, query)
        self.assertEqual(self.get(token=False)[0], 401)

    def test_asking_for_insights_writes_nothing(self):
        self.confirm_notes(1)
        before = self.runtime.recent_activity(100)
        self.get()
        self.get("?days=90")
        self.assertEqual(self.runtime.recent_activity(100), before)
