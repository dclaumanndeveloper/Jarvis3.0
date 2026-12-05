import json
import zipfile
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.external_calendars import ExternalCalendars
from jarvis_core.local_api import LocalApiServer
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from regression_helpers import OfflineCase
from test_calendar_providers import connection
from test_external_calendars import FakeCalendarWorker, FakeOAuth, FakeVault, form


class ExternalCalendarAPITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.registry, self.vault, self.worker = (
            CapabilityRegistry(),
            FakeVault(),
            FakeCalendarWorker(),
        )
        self.service = ExternalCalendars(
            self.root, self.registry, vault=self.vault, worker=self.worker, oauth_factory=FakeOAuth
        )
        self.runtime = CoreRuntime(
            self.registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        for capability in ("calendar_accounts", "google_calendar", "outlook_calendar"):
            self.runtime.register_executor(capability, self.service)
        self.server = LocalApiServer(
            self.runtime,
            self.registry,
            calendars=self.service,
            backups=LocalBackupService(self.root),
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None, *, project=None, bad_auth=False, headers_only=False):
        project = project if project is not None else self.root.name
        if path == "/v1/calendars":
            path += "?project_id=" + project
        body = (
            None
            if payload is None
            else b""
            if bad_auth or headers_only
            else json.dumps({**payload, "project_id": project}).encode()
        )
        request = Request(
            self.server.url + path,
            data=body,
            headers={
                "Authorization": "Bearer " + ("bad" if bad_auth else self.server.token),
                "Content-Type": "application/json",
            },
        )
        try:
            # A loaded Windows CI runner can take longer to schedule the local server;
            # the assertions still require the same response and state transitions.
            with urlopen(request, timeout=10) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def review(self, action, provider="google", **parameters):
        code, review = self.request(
            "/v1/calendars/preview", {"provider": provider, "action": action, **parameters}
        )
        self.assertEqual(code, 200, review)
        return review

    def approve(self, review):
        code, result = self.request(
            "/v1/calendars/proposals", {key: review[key] for key in ("request_id", "payload_hash")}
        )
        self.assertEqual(code, 201, result)
        return result

    def confirm(self, approval, token=None):
        return self.request(
            f"/v1/note-proposals/{approval['approval_id']}/confirm",
            {"token": approval["token"] if token is None else token},
        )

    def perform(self, action, provider="google", **parameters):
        result = self.confirm(self.approve(self.review(action, provider, **parameters)))
        self.assertEqual(result[1]["state"], "dispatched", result)
        self.join(self.service)
        return self.request("/v1/calendars")[1]

    def restore(self, provider="google", writable=True):
        self.vault.items[provider] = connection(provider, writable)
        return self.perform("restore", provider)

    def test_authentication_project_and_no_startup_network_for_all_routes(self):
        for path, payload in (
            ("/v1/calendars", None),
            ("/v1/calendars/preview", {}),
            ("/v1/calendars/proposals", {}),
            ("/v1/calendars/auth-url", {}),
            ("/v1/calendars/discard", {}),
        ):
            self.assertEqual(self.request(path, payload, bad_auth=True)[0], 401)
            self.assertEqual(self.request(path, payload, project="other")[0], 409)
        self.assertEqual(self.vault.calls, [])
        self.assertEqual(self.worker.calls, [])

    def test_google_and_outlook_connect_token_redaction_confirmation_once(self):
        for provider in ("google", "outlook"):
            review = self.review(
                "connect",
                provider,
                client_id="synthetic-client",
                client_secret="synthetic-app-secret" if provider == "google" else "",
                writable=True,
            )
            self.assertNotIn("synthetic-app-secret", repr(review))
            before = len(self.worker.calls)
            approval = self.approve(review)
            self.assertEqual(len(self.worker.calls), before)
            self.assertEqual(self.confirm(approval, token="wrong")[0], 422)
            self.assertEqual(self.confirm(approval)[1]["state"], "dispatched")
            self.join(self.service)
            self.assertEqual(self.confirm(approval)[0], 422)
            state = self.request("/v1/calendars")[1]
            self.assertTrue(state["accounts"][provider]["connected"])
            self.assertNotIn("synthetic-new-access", repr(state))
            self.assertNotIn("synthetic-new-refresh", repr(state))

    def test_both_provider_crud_requires_review_snapshot_and_verified_receipts(self):
        for provider in ("google", "outlook"):
            self.restore(provider)
            state = self.perform("list", provider, **form())
            snapshot = state["accounts"][provider]["snapshot"]
            event_id = snapshot["events"][0]["id"]
            state = self.perform(
                "update", provider, event_id=event_id, snapshot_id=snapshot["snapshot_id"], **form()
            )
            self.assertIsNone(state["accounts"][provider]["snapshot"])
            state = self.perform("list", provider, **form())
            snapshot = state["accounts"][provider]["snapshot"]
            self.perform("delete", provider, event_id=event_id, snapshot_id=snapshot["snapshot_id"])
            state = self.perform("create", provider, **form())
            self.assertEqual(state["operations"][-1]["state"], "confirmed")
        self.service.drain_audit(self.runtime.record_scheduled_effect)
        self.assertNotIn(form()["body"], repr(self.runtime.recent_activity()))

    def test_readonly_and_unselected_events_block_mutations(self):
        self.restore(writable=False)
        self.assertEqual(
            self.request(
                "/v1/calendars/preview", {"provider": "google", "action": "create", **form()}
            )[0],
            422,
        )
        self.assertEqual(
            self.request(
                "/v1/calendars/preview",
                {"provider": "google", "action": "delete", "event_id": "arbitrary"},
            )[0],
            422,
        )
        self.assertEqual(self.worker.calls, [])

    def test_discard_revokes_pending_approval_and_does_not_forget_saved_account(self):
        self.restore()
        approval = self.approve(self.review("create", **form()))
        self.assertEqual(self.request("/v1/calendars/discard", {})[0], 200)
        self.assertEqual(self.confirm(approval)[0], 422)
        self.assertTrue(self.service.status()["accounts"]["google"]["connected"])
        self.assertIn("google", self.vault.items)
        self.assertEqual(self.worker.calls, [])

    def test_cancel_live_job_restore_guard_and_wrong_project_cannot_cancel(self):
        self.restore()
        self.worker.block = True
        approval = self.approve(self.review("list", **form()))
        self.confirm(approval)
        self.assertTrue(self.worker.started.wait(1))
        self.assertEqual(self.request("/v1/backups/restore", {}, headers_only=True)[0], 409)
        self.assertEqual(self.request("/v1/calendars/discard", {}, project="other")[0], 409)
        self.assertTrue(self.service.status()["busy"])
        self.request("/v1/calendars/discard", {})
        self.join(self.service)
        self.assertEqual(self.service.status()["operations"][-1]["state"], "uncertain")
        self.assertEqual(len(self.worker.calls), 1)

    def test_backup_restore_clears_ram_connections_and_approvals_but_does_not_restore_tokens(self):
        self.restore()
        self.perform("list", **form())
        code, backup = self.request("/v1/backups", {})
        self.assertEqual(code, 201)
        with zipfile.ZipFile(backup["path"]) as archive:
            self.assertIn("external-calendars.json", archive.namelist())
            for name in archive.namelist():
                raw = archive.read(name)
                self.assertNotIn(b"synthetic-access", raw)
                self.assertNotIn(b"synthetic-refresh", raw)
                self.assertNotIn(b"synthetic-app-secret", raw)
        approval = self.approve(self.review("create", **form()))
        self.assertEqual(self.request("/v1/backups/restore", {"path": backup["path"]})[0], 200)
        self.assertFalse(self.service.status()["accounts"]["google"]["connected"])
        self.assertIsNone(self.service.status()["accounts"]["google"]["snapshot"])
        self.assertEqual(self.confirm(approval)[0], 422)
        self.assertIn("google", self.vault.items)
        self.assertEqual(len(self.worker.calls), 1)

    def test_no_oauth_url_without_reviewed_active_login_and_history_clear_is_local(self):
        self.assertEqual(self.request("/v1/calendars/auth-url", {"provider": "google"})[0], 422)
        self.restore()
        review = self.review("clear_history")
        self.assertEqual(len(self.service.status()["operations"]), 1)
        receipt = self.confirm(self.approve(review))
        self.assertEqual(receipt[1]["state"], "confirmed")
        self.assertEqual(self.service.status()["operations"], [])
        self.assertTrue(self.service.status()["accounts"]["google"]["connected"])
        self.assertEqual(self.worker.calls, [])
