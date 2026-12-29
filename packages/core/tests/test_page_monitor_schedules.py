from copy import deepcopy
from unittest.mock import patch

import test_page_monitors as manual
from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.page_monitors import PageMonitors
from jarvis_core.productivity import ProductivityHub
from jarvis_core.tasks import LocalTaskExecutor
from jarvis_core.web_research import digest
from regression_helpers import OfflineCase, proposal


class ScheduledMonitorTests(OfflineCase):
    apply = manual.MonitorTests.apply
    create = manual.MonitorTests.create
    check = manual.MonitorTests.check
    adopt = manual.MonitorTests.adopt

    def setUp(self):
        super().setUp()
        self.registry = CapabilityRegistry()
        self.research, self.fake = manual.FakeResearchSettings(), manual.FakeMonitorFetch()
        self.service = PageMonitors(self.root, self.registry, self.research, worker=self.fake)
        self.addCleanup(self.service.close)
        self.now = 2000000000
        self.service.schedules.clock = lambda: self.now

    def baseline(self):
        key = self.create()
        self.adopt(self.check(key))
        self.service.discard()
        return key

    def schedule(self, key, interval=15, count=2):
        review = self.service.prepare(
            "schedule", {"monitor_id": key, "interval": interval, "count": count}
        )
        self.assertEqual(self.apply(review).state.value, "confirmed")
        return review

    def due(self):
        self.now += 900
        self.service.schedules.tick()
        self.join(self.service)

    def test_preview_requires_baseline_and_settings_and_has_no_network(self):
        key = self.create()
        with self.assertRaises(ValueError):
            self.schedule(key)
        self.adopt(self.check(key))
        before = len(self.fake.calls)
        review = self.service.prepare("schedule", {"monitor_id": key, "interval": 15, "count": 2})
        self.assertEqual(len(self.fake.calls), before)
        self.assertFalse(self.service.schedules.path.exists())
        self.research.value["enabled"] = False
        self.assertEqual(self.apply(review).state.value, "failed")

    def test_limits_exact_confirmation_and_delayed_first_read(self):
        key = self.baseline()
        for interval, count in ((14, 2), (1441, 2), (True, 2), (15, 0), (15, 25), (15, True)):
            with self.assertRaises(ValueError):
                self.schedule(key, interval, count)
        review = self.schedule(key)
        self.assertEqual(self.apply(review).state.value, "failed")
        self.service.schedules.tick()
        self.assertEqual(len(self.fake.calls), 1)
        self.now += 899
        self.service.schedules.tick()
        self.assertEqual(len(self.fake.calls), 1)
        self.now += 1
        self.service.schedules.tick()
        self.join(self.service)
        self.assertEqual(len(self.fake.calls), 2)

    def test_changed_alert_dedup_and_resolve_preserve_baseline(self):
        key = self.baseline()
        baseline = deepcopy(self.service.read())
        self.schedule(key)
        self.fake.text = "Conteúdo alterado <script>não executar</script>"
        self.due()
        hub = ProductivityHub(
            self.root,
            LocalTaskExecutor(self.root / "tasks"),
            page_alerts=self.service.schedules.alerts,
        )
        item = hub.snapshot()["items"][0]
        self.assertEqual(item["kind"], "page_monitor")
        self.assertNotIn("script", item["body"])
        self.assertEqual(
            hub(proposal("productivity", "inbox_resolve", {"item_id": item["id"]})).state.value,
            "confirmed",
        )
        self.service.discard()
        self.due()
        self.assertEqual(len(hub.snapshot()["items"]), 1)
        self.assertFalse(hub.snapshot()["items"][0]["visible"])
        self.assertEqual(self.service.read(), baseline)
        self.assertEqual(self.service.schedules.read()["schedules"][key]["state"], "completed")
        self.service.discard()
        self.due()
        self.assertEqual(len(self.fake.calls), 3)

    def test_equal_text_does_not_alert(self):
        key = self.baseline()
        self.schedule(key, count=1)
        self.due()
        self.assertEqual(self.service.schedules.alerts(), [])
        self.assertEqual(self.service.schedules.read()["schedules"][key]["remaining"], 0)

    def test_restart_stops_armed_and_recovers_running_as_uncertain(self):
        key = self.baseline()
        self.schedule(key)
        other = PageMonitors(
            self.root, CapabilityRegistry(), self.research, worker=self.fake, clock=lambda: self.now
        )
        self.addCleanup(other.close)
        self.assertEqual(other.schedules.read()["schedules"][key]["state"], "scheduled")
        self.assertIn(key, other.schedules.armed)
        other.schedules.recover(resume=False)
        self.assertEqual(other.schedules.read()["schedules"][key]["state"], "stopped")
        self.now += 900
        other.schedules.tick()
        self.assertEqual(len(self.fake.calls), 1)
        self.service.schedules.armed.clear()
        self.schedule(key)
        self.fake.block = True
        self.now += 900
        self.service.schedules.tick()
        self.assertTrue(self.fake.started.wait(1))
        other.schedules.recover()
        self.assertEqual(other.schedules.read()["schedules"][key]["state"], "uncertain")
        self.service.discard()
        self.join(self.service)
        self.assertEqual(len(self.fake.calls), 2)

    def test_missed_due_no_catchup(self):
        key = self.baseline()
        self.schedule(key)
        self.now += 961
        self.service.schedules.tick()
        self.assertEqual(self.service.schedules.read()["schedules"][key]["state"], "missed")
        self.now += 900
        self.service.schedules.tick()
        self.assertEqual(len(self.fake.calls), 1)

    def test_research_change_stops_without_fetch(self):
        key = self.baseline()
        self.schedule(key)
        self.research.value["endpoint"] = "changed"
        self.due()
        self.assertEqual(len(self.fake.calls), 1)
        self.assertEqual(self.service.schedules.read()["schedules"][key]["state"], "stopped")

    def test_pause_resume_never_rearms_old_schedule(self):
        key = self.baseline()
        self.schedule(key)
        self.assertEqual(
            self.apply(self.service.prepare("pause", {"monitor_id": key})).state.value, "confirmed"
        )
        self.assertEqual(
            self.apply(self.service.prepare("resume", {"monitor_id": key})).state.value, "confirmed"
        )
        self.due()
        self.assertEqual(len(self.fake.calls), 1)
        self.assertEqual(self.service.schedules.read()["schedules"], {})

    def test_http_failure_stops_and_does_not_alert_or_retry(self):
        key = self.baseline()
        self.schedule(key)
        self.fake.error = True
        self.due()
        self.assertEqual(self.service.schedules.read()["schedules"][key]["state"], "uncertain")
        self.assertEqual(self.service.schedules.alerts(), [])
        self.due()
        self.assertEqual(len(self.fake.calls), 2)

    def test_cancel_active_stops_no_retry(self):
        key = self.baseline()
        self.schedule(key)
        self.fake.block = True
        self.now += 900
        self.service.schedules.tick()
        self.service.schedules.tick()
        self.service.discard()
        self.join(self.service)
        self.due()
        self.assertEqual(len(self.fake.calls), 2)
        self.assertFalse(self.service.status()["busy"])

    def test_claim_write_failure_prevents_any_network_and_rearms_nothing(self):
        key = self.baseline()
        self.schedule(key)
        with patch.object(self.service.schedules, "write", side_effect=OSError("disk")):
            self.due()
        self.assertEqual(len(self.fake.calls), 1)
        self.assertFalse(self.service.schedules.armed)
        self.assertIsNotNone(self.service.schedules.error)

    def test_result_write_failure_blocks_repetition_and_is_uncertain(self):
        key = self.baseline()
        self.schedule(key)
        original = self.service.schedules.write

        def write(data, expected):
            if data["schedules"][key]["state"] != "running":
                raise OSError("disk")
            return original(data, expected)

        with patch.object(self.service.schedules, "write", side_effect=write):
            self.due()
        self.assertEqual(self.service.schedules.read()["schedules"][key]["state"], "running")
        self.assertFalse(self.service.schedules.armed)
        self.due()
        self.assertEqual(len(self.fake.calls), 2)
        receipts = []
        self.service.drain_audit(lambda *entry: receipts.append(entry))
        self.assertTrue(any(receipt.state.value == "uncertain" for _, receipt in receipts))

    def test_other_projects_cannot_use_sealed_preview(self):
        key = self.baseline()
        review = self.service.prepare("schedule", {"monitor_id": key, "interval": 15, "count": 1})
        other = PageMonitors(
            self.root / "other", CapabilityRegistry(), self.research, worker=self.fake
        )
        self.addCleanup(other.close)
        receipt = other(
            proposal(
                "page_monitors", "apply", {k: review[k] for k in ("request_id", "payload_hash")}
            )
        )
        self.assertEqual(receipt.state.value, "failed")
        self.assertFalse(other.schedules.path.exists())

    def test_corruption_preserved_manual_monitor_still_readable(self):
        key = self.baseline()
        self.service.schedules.path.write_text("broken", encoding="utf-8")
        self.service.schedules.recover()
        self.assertIsNotNone(self.service.status()["schedules"]["error"])
        self.assertEqual(self.service.reference(key)["id"], key)
        self.assertEqual(self.service.schedules.alerts(), [])
        self.assertEqual(self.service.schedules.path.read_text(), "broken")

    def test_unschedule_and_clear_alerts_preserve_reference(self):
        key = self.baseline()
        before = self.service.read()
        self.schedule(key)
        self.fake.text = "Mudança sintética"
        self.due()
        self.service.discard()
        self.assertEqual(
            self.apply(self.service.prepare("unschedule", {"monitor_id": key})).state.value,
            "confirmed",
        )
        self.assertEqual(len(self.service.schedules.alerts()), 1)
        self.assertEqual(
            self.apply(self.service.prepare("clear_alerts", {})).state.value, "confirmed"
        )
        self.assertEqual(self.service.schedules.alerts(), [])
        self.assertEqual(self.service.read(), before)

    def test_multiple_due_monitors_run_serially_without_candidate_blocking(self):
        first = self.baseline()
        second = self.create("https://example.org/other")
        self.adopt(self.check(second))
        self.service.discard()
        self.schedule(first, count=1)
        self.schedule(second, count=1)
        self.fake.text = "Alteração para ambos"
        self.due()
        self.service.schedules.tick()
        self.join(self.service)
        self.assertEqual(len(self.fake.calls), 4)
        self.assertEqual(len(self.service.schedules.alerts()), 2)
        self.assertTrue(
            all(
                item["state"] == "completed"
                for item in self.service.schedules.read()["schedules"].values()
            )
        )

    def test_reservation_precedes_fetch(self):
        key = self.baseline()
        self.schedule(key)
        fake = self.fake

        def worker(request, cancel):
            item = self.service.schedules.read()["schedules"][key]
            self.assertEqual(item["state"], "running")
            self.assertEqual(item["remaining"], 1)
            return fake(request, cancel)

        self.service.worker = worker
        self.due()
        self.assertIsNotNone(self.service.status()["candidate"])

    def test_full_alert_file_stops_without_dropping_existing_alerts(self):
        key = self.baseline()
        self.schedule(key)
        data = self.service.schedules.read()
        expected = digest(data)
        data["alerts"] = {
            f"{i:032x}": {
                "id": f"{i:032x}",
                "title": "Alerta",
                "body": "Sintético",
                "kind": "page_monitor",
            }
            for i in range(100)
        }
        self.service.schedules.write(data, expected)
        self.due()
        self.assertEqual(len(self.fake.calls), 1)
        self.assertEqual(len(self.service.schedules.alerts()), 100)
        self.assertEqual(self.service.schedules.read()["schedules"][key]["state"], "stopped")

    def test_disk_edit_cannot_extend_or_advance_authorized_sequence(self):
        key = self.baseline()
        self.schedule(key, count=1)
        data = self.service.schedules.read()
        expected = digest(data)
        data["schedules"][key].update(remaining=24, interval=1440, due=self.now)
        self.service.schedules.write(data, expected)
        self.service.schedules.tick()
        self.assertEqual(len(self.fake.calls), 1)
        self.assertFalse(self.service.schedules.armed)
        self.assertEqual(self.service.schedules.read()["schedules"][key]["state"], "stopped")
