import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.local_api import LocalApiServer
from jarvis_core.page_monitors import PageMonitors
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from regression_helpers import OfflineCase
from test_page_monitors import FakeMonitorFetch, FakeResearchSettings


class MonitorAPITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.registry, self.research, self.fake = (
            CapabilityRegistry(),
            FakeResearchSettings(),
            FakeMonitorFetch(),
        )
        self.service = PageMonitors(self.root, self.registry, self.research, worker=self.fake)
        self.runtime = CoreRuntime(
            self.registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        self.runtime.register_executor("page_monitors", self.service)
        self.server = LocalApiServer(
            self.runtime,
            self.registry,
            page_monitors=self.service,
            backups=LocalBackupService(self.root),
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None, *, project=None, invalid_auth=False, headers_only=False):
        project = self.root.name if project is None else project
        if path == "/v1/page-monitors":
            path += "?project_id=" + project
        body = (
            None
            if payload is None
            else b""
            if invalid_auth or headers_only
            else json.dumps({**payload, "project_id": project}).encode()
        )
        request = Request(
            self.server.url + path,
            data=body,
            headers={
                "Authorization": "Bearer " + ("wrong" if invalid_auth else self.server.token),
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(request, timeout=3) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def prepare(self, action, **parameters):
        code, review = self.request("/v1/page-monitors/preview", {"action": action, **parameters})
        self.assertEqual(code, 200, review)
        return review

    def propose(self, review):
        code, approval = self.request(
            "/v1/page-monitors/proposals",
            {key: review[key] for key in ("request_id", "payload_hash")},
        )
        self.assertEqual(code, 201, approval)
        return approval

    def confirm(self, approval, token=None):
        return self.request(
            f"/v1/note-proposals/{approval['approval_id']}/confirm",
            {"token": approval["token"] if token is None else token},
        )

    def apply(self, action, **parameters):
        return self.confirm(self.propose(self.prepare(action, **parameters)))

    def create(self):
        self.assertEqual(
            self.apply(
                "create",
                title="Página de teste",
                url="https://example.org/page?token=synthetic-private",
            )[1]["state"],
            "confirmed",
        )
        return self.request("/v1/page-monitors")[1]["monitors"][0]["id"]

    def check(self, identifier):
        self.assertEqual(self.apply("check", monitor_id=identifier)[1]["state"], "dispatched")
        self.join(self.service)
        return self.request("/v1/page-monitors")[1]["candidate"]

    def test_authentication_and_project_guards_for_every_route(self):
        for path, payload in (
            ("/v1/page-monitors", None),
            ("/v1/page-monitors/preview", {}),
            ("/v1/page-monitors/proposals", {}),
            ("/v1/page-monitors/reference", {}),
            ("/v1/page-monitors/discard", {}),
        ):
            self.assertEqual(self.request(path, payload, invalid_auth=True)[0], 401)
            self.assertEqual(self.request(path, payload, project="other")[0], 409)
        self.assertEqual(self.fake.calls, [])

    def test_create_and_list_no_network_then_read_and_adopt_separately(self):
        review = self.prepare("create", title="Teste", url="https://example.org/page")
        self.assertFalse(self.service.path.exists())
        approval = self.propose(review)
        self.assertEqual(self.confirm(approval, token="wrong")[0], 422)
        self.assertEqual(self.confirm(approval)[1]["state"], "confirmed")
        self.assertEqual(self.confirm(approval)[0], 422)
        identifier = self.request("/v1/page-monitors")[1]["monitors"][0]["id"]
        self.assertEqual(self.fake.calls, [])
        candidate = self.check(identifier)
        self.assertIsNone(
            self.request("/v1/page-monitors/reference", {"monitor_id": identifier})[1]["baseline"]
        )
        self.assertEqual(
            self.apply(
                "adopt",
                candidate_id=candidate["candidate_id"],
                candidate_hash=candidate["candidate_hash"],
            )[1]["state"],
            "confirmed",
        )
        self.assertEqual(
            self.request("/v1/page-monitors/reference", {"monitor_id": identifier})[1]["baseline"][
                "text"
            ],
            self.fake.text,
        )
        self.assertEqual(len(self.fake.calls), 1)
        self.assertEqual(self.runtime.recent_messages(), ())

    def test_discard_revokes_approval_without_changing_saved_reference(self):
        identifier = self.create()
        candidate = self.check(identifier)
        self.apply(
            "adopt",
            candidate_id=candidate["candidate_id"],
            candidate_hash=candidate["candidate_hash"],
        )
        before = self.service.path.read_bytes()
        approval = self.propose(self.prepare("delete", monitor_id=identifier))
        self.assertEqual(self.request("/v1/page-monitors/discard", {})[0], 200)
        self.assertEqual(self.confirm(approval)[0], 422)
        self.assertEqual(self.service.path.read_bytes(), before)

    def test_pause_resume_never_auto_check_and_duplicate_url_rejected(self):
        identifier = self.create()
        self.apply("pause", monitor_id=identifier)
        self.assertEqual(
            self.request(
                "/v1/page-monitors/preview", {"action": "check", "monitor_id": identifier}
            )[0],
            422,
        )
        self.apply("resume", monitor_id=identifier)
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(
            self.request(
                "/v1/page-monitors/preview",
                {
                    "action": "create",
                    "title": "duplicate",
                    "url": "https://example.org/page?token=synthetic-private",
                },
            )[0],
            422,
        )

    def test_live_cancel_guard_restore_and_wrong_project_does_not_cancel(self):
        identifier = self.create()
        _, backup = self.request("/v1/backups", {})
        self.fake.block = True
        self.apply("check", monitor_id=identifier)
        self.assertTrue(self.fake.started.wait(2))
        self.assertEqual(self.request("/v1/backups/restore", {}, headers_only=True)[0], 409)
        self.assertEqual(self.request("/v1/page-monitors/discard", {}, project="other")[0], 409)
        self.assertTrue(self.service.status()["busy"])
        self.request("/v1/page-monitors/discard", {})
        self.join(self.service)
        self.assertEqual(len(self.fake.calls), 1)
        self.assertIsNone(self.service.status()["candidate"])
        self.assertEqual(self.request("/v1/backups/restore", {"path": backup["path"]})[0], 200)

    def test_backup_restore_invalidates_ram_consent_and_restores_reference(self):
        identifier = self.create()
        candidate = self.check(identifier)
        self.apply(
            "adopt",
            candidate_id=candidate["candidate_id"],
            candidate_hash=candidate["candidate_hash"],
        )
        _, backup = self.request("/v1/backups", {})
        self.fake.text = "Nova leitura sintética, sem ações automáticas."
        candidate = self.check(identifier)
        approval = self.propose(
            self.prepare(
                "adopt",
                candidate_id=candidate["candidate_id"],
                candidate_hash=candidate["candidate_hash"],
            )
        )
        self.assertEqual(self.request("/v1/backups/restore", {"path": backup["path"]})[0], 200)
        self.assertEqual(self.confirm(approval)[0], 422)
        self.assertIsNone(self.service.status()["candidate"])
        self.assertNotEqual(self.service.reference(identifier)["baseline"]["text"], self.fake.text)

    def test_audit_has_no_page_text_or_full_url_query(self):
        identifier = self.create()
        candidate = self.check(identifier)
        self.apply(
            "adopt",
            candidate_id=candidate["candidate_id"],
            candidate_hash=candidate["candidate_hash"],
        )
        self.service.drain_audit(self.runtime.record_scheduled_effect)
        audit = repr(self.runtime.recent_activity())
        self.assertNotIn(self.fake.text, audit)
        self.assertNotIn("synthetic-private", audit)
        self.assertIn("synthetic-private", self.service.path.read_text())

    def scheduled_baseline(self):
        identifier = self.create()
        candidate = self.check(identifier)
        self.apply(
            "adopt",
            candidate_id=candidate["candidate_id"],
            candidate_hash=candidate["candidate_hash"],
        )
        self.service.discard()
        self.now = 2000000000
        self.service.schedules.clock = lambda: self.now
        return identifier

    def test_schedule_confirmation_one_use_and_project_guard(self):
        identifier = self.scheduled_baseline()
        review = self.prepare("schedule", monitor_id=identifier, interval=15, count=2)
        approval = self.propose(review)
        self.assertEqual(len(self.fake.calls), 1)
        self.assertFalse(self.service.schedules.path.exists())
        self.assertEqual(
            self.request("/v1/page-monitors/proposals", review, project="other")[0], 409
        )
        self.assertEqual(self.confirm(approval, token="wrong")[0], 422)
        self.assertEqual(self.confirm(approval)[1]["state"], "confirmed")
        self.assertEqual(self.confirm(approval)[0], 422)
        self.assertEqual(len(self.fake.calls), 1)
        self.now += 900
        self.service.schedules.tick()
        self.join(self.service)
        self.assertEqual(len(self.fake.calls), 2)

    def test_idle_api_loop_dispatches_due_schedule_without_panel_polling(self):
        identifier = self.scheduled_baseline()
        self.fake.started.clear()
        self.apply("schedule", monitor_id=identifier, interval=15, count=1)
        self.fake.text = "Alteração detectada com painel fechado e projeto aberto."
        self.now += 900
        # No explicit tick/status request: serve_forever must service the schedule.
        self.assertTrue(self.fake.started.wait(3))
        self.join(self.service)
        self.assertEqual(len(self.fake.calls), 2)
        self.assertEqual(len(self.service.schedules.alerts()), 1)
        self.assertEqual(
            self.service.schedules.read()["schedules"][identifier]["state"], "completed"
        )

    def test_schedule_alert_visible_in_productivity_and_does_not_leak_query(self):
        from jarvis_core.tasks import LocalTaskExecutor

        self.server._tasks = LocalTaskExecutor(self.root / "tasks")
        identifier = self.scheduled_baseline()
        before = self.service.reference(identifier)
        self.apply("schedule", monitor_id=identifier, interval=15, count=1)
        self.fake.text = "Texto remoto alterado que não deve aparecer na caixa."
        self.now += 900
        self.service.schedules.tick()
        self.join(self.service)
        code, snapshot = self.request("/v1/productivity-hub")
        self.assertEqual(code, 200)
        self.assertEqual(len(snapshot["items"]), 1)
        self.assertEqual(snapshot["items"][0]["kind"], "page_monitor")
        self.assertNotIn(self.fake.text, repr(snapshot))
        self.assertNotIn("synthetic-private", repr(snapshot))
        self.assertEqual(self.service.reference(identifier), before)
        self.service.drain_audit(self.runtime.record_scheduled_effect)
        self.assertIn("Leitura programada reservada", repr(self.runtime.recent_activity()))

    def test_restored_schedule_and_ram_approval_cannot_restart_reading(self):
        identifier = self.scheduled_baseline()
        self.apply("schedule", monitor_id=identifier, interval=15, count=2)
        _, backup = self.request("/v1/backups", {})
        self.assertIn(
            "page-monitor-schedules.json",
            self.server._backups.preview(Path(backup["path"]))["files"],
        )
        approval = self.propose(
            self.prepare("schedule", monitor_id=identifier, interval=15, count=3)
        )
        self.assertEqual(self.request("/v1/backups/restore", {"path": backup["path"]})[0], 200)
        self.assertEqual(self.confirm(approval)[0], 422)
        self.assertEqual(self.service.schedules.read()["schedules"][identifier]["state"], "stopped")
        self.now += 900
        self.service.schedules.tick()
        self.assertEqual(len(self.fake.calls), 1)

    def test_cancel_scheduled_read_then_stop_and_clear_alerts_are_reviewed(self):
        identifier = self.scheduled_baseline()
        self.apply("schedule", monitor_id=identifier, interval=15, count=2)
        self.fake.block = True
        self.now += 900
        self.service.schedules.tick()
        self.assertEqual(self.request("/v1/backups/restore", {}, headers_only=True)[0], 409)
        self.assertEqual(self.request("/v1/page-monitors/discard", {}, project="other")[0], 409)
        self.request("/v1/page-monitors/discard", {})
        self.join(self.service)
        self.assertEqual(
            self.service.schedules.read()["schedules"][identifier]["state"], "uncertain"
        )
        self.assertEqual(self.apply("unschedule", monitor_id=identifier)[1]["state"], "confirmed")
        self.assertEqual(self.apply("clear_alerts")[1]["state"], "confirmed")
        self.now += 900
        self.service.schedules.tick()
        self.assertEqual(len(self.fake.calls), 2)
