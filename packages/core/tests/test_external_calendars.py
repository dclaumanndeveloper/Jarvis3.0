import json
import zipfile
from copy import deepcopy
from threading import Event
from unittest.mock import patch

from jarvis_core.backups import LocalBackupService
from jarvis_core.calendar_providers import execute
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState
from jarvis_core.external_calendars import ExternalCalendars, event_spec, query_spec
from regression_helpers import OfflineCase, proposal
from test_calendar_providers import FakeCalendarHTTP, connection


class FakeVault:
    def __init__(self):
        self.items, self.calls, self.fail = {}, [], False

    def load(self, provider):
        self.calls.append(("load", provider))
        if self.fail or provider not in self.items:
            raise ValueError("Cofre de teste indisponível")
        return deepcopy(self.items[provider])

    def save(self, provider, value):
        self.calls.append(("save", provider))
        if self.fail:
            raise OSError("Cofre de teste bloqueado")
        self.items[provider] = deepcopy(value)

    def forget(self, provider):
        self.calls.append(("forget", provider))
        if self.fail:
            raise OSError("Cofre de teste bloqueado")
        self.items.pop(provider, None)


class FakeOAuth:
    def __init__(self, provider, config):
        self.url = (
            "https://accounts.google.com/o/oauth2/v2/auth?state=synthetic"
            if provider == "google"
            else "https://login.microsoftonline.com/common/oauth2/v2.0/authorize?state=synthetic"
        )
        self.verifier, self.redirect_uri = (
            "synthetic-verifier",
            "http://127.0.0.1:1234/oauth/callback",
        )

    def wait(self, cancel):
        if cancel.is_set():
            raise ValueError("Cancelled")
        return "synthetic-code"


class FakeCalendarWorker:
    def __init__(self):
        self.http = {provider: FakeCalendarHTTP(provider) for provider in ("google", "outlook")}
        self.calls, self.started = [], Event()
        self.block = False

    def __call__(self, value, cancel):
        self.calls.append(deepcopy(value))
        self.started.set()
        if self.block:
            cancel.wait(4)
            raise InterruptedError()
        return execute(value, self.http[value["provider"]])


def form():
    return {
        "title": "Título revisado",
        "body": "Texto não confiável <script>literal</script>",
        "location": "Local",
        "start": "2030-01-01T09:00",
        "end": "2030-01-01T10:00",
        "zone": "America/Sao_Paulo",
        "fold": 0,
        "end_fold": 0,
    }


class ExternalCalendarTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.vault, self.worker, self.registry = (
            FakeVault(),
            FakeCalendarWorker(),
            CapabilityRegistry(),
        )
        self.service = ExternalCalendars(
            self.root, self.registry, vault=self.vault, worker=self.worker, oauth_factory=FakeOAuth
        )
        self.addCleanup(self.service.close)

    def apply(self, review):
        parameters = {key: review[key] for key in ("request_id", "payload_hash")}
        return self.service(proposal(self.service.capability(parameters), "apply", parameters))

    def perform(self, action, provider="google", **parameters):
        review = self.service.prepare(provider, action, parameters)
        receipt = self.apply(review)
        self.assertEqual(receipt.state.value, "dispatched")
        self.join(self.service)
        self.assertEqual(
            list(self.service.journal()["operations"].values())[-1]["state"], "confirmed"
        )
        return self.service.status()

    def restore(self, provider="google", writable=True):
        self.vault.items[provider] = connection(provider, writable)
        self.perform("restore", provider)

    def listing(self, provider="google"):
        self.perform("list", provider, **form())
        return self.service.status()["accounts"][provider]["snapshot"]

    def test_startup_does_not_unlock_vault_create_files_or_contact_network(self):
        self.assertEqual(self.service.status()["operations"], [])
        self.assertEqual(self.vault.calls, [])
        self.assertEqual(self.worker.calls, [])
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(self.registry.status("google_calendar").state, CapabilityState.DISABLED)

    def test_connect_preview_never_leaks_secret_or_dispatches_before_confirm(self):
        review = self.service.prepare(
            "google",
            "connect",
            {
                "client_id": "synthetic-client",
                "client_secret": "synthetic-app-secret",
                "writable": True,
            },
        )
        self.assertNotIn("synthetic-app-secret", repr(review))
        self.assertNotIn("client_secret", repr(review))
        self.assertEqual(self.worker.calls, [])
        self.assertEqual(self.vault.calls, [])
        self.assertEqual(self.apply(review).state.value, "dispatched")
        self.join(self.service)
        state = self.service.status()
        self.assertTrue(state["accounts"]["google"]["connected"])
        self.assertNotIn("synthetic-app-secret", repr(state))
        self.assertNotIn("synthetic-new-access", repr(state))
        self.assertNotIn("synthetic-app-secret", self.service.path.read_text())
        self.assertIn("google", self.vault.items)

    def test_restore_both_is_local_and_account_scoped(self):
        self.restore("google")
        self.restore("outlook", writable=False)
        self.assertEqual(self.worker.calls, [])
        self.assertTrue(self.service.status()["accounts"]["google"]["writable"])
        self.assertFalse(self.service.status()["accounts"]["outlook"]["writable"])
        with self.assertRaises(ValueError):
            self.service.prepare("outlook", "create", form())

    def test_create_uses_sealed_data_and_confirms_after_re_read(self):
        for provider in ("google", "outlook"):
            self.restore(provider)
            review = self.service.prepare(provider, "create", form())
            review["preview"]["spec"]["title"] = "Tentativa de alterar a prévia pública"
            self.assertEqual(self.apply(review).state.value, "dispatched")
            self.join(self.service)
            self.assertEqual(self.worker.calls[-1]["spec"]["title"], "Título revisado")
            item = list(self.service.journal()["operations"].values())[-1]
            self.assertEqual(item["state"], "confirmed")
            with self.assertRaises(ValueError):
                self.apply(review)

    def test_update_delete_require_fresh_selected_snapshot_and_cannot_target_arbitrary_id(self):
        self.restore()
        snapshot = self.listing()
        for identifier in ("unknown-id", "../arbitrary"):
            with self.assertRaises(ValueError):
                self.service.prepare(
                    "google",
                    "delete",
                    {"snapshot_id": snapshot["snapshot_id"], "event_id": identifier},
                )
        event_id = snapshot["events"][0]["id"]
        self.perform("update", event_id=event_id, snapshot_id=snapshot["snapshot_id"], **form())
        self.assertIsNone(self.service.status()["accounts"]["google"]["snapshot"])
        snapshot = self.listing()
        self.perform("delete", event_id=event_id, snapshot_id=snapshot["snapshot_id"])
        self.assertIsNone(self.worker.http["google"].raw)

    def test_hash_expiry_and_wrong_project_or_capability_block_dispatch(self):
        self.restore()
        review = self.service.prepare("google", "create", form())
        parameters = {key: review[key] for key in ("request_id", "payload_hash")}
        self.assertEqual(
            self.service(proposal("calendar_accounts", "apply", parameters)).state.value, "failed"
        )
        other = ExternalCalendars(
            self.root / "other", CapabilityRegistry(), vault=self.vault, worker=self.worker
        )
        self.addCleanup(other.close)
        self.assertEqual(
            other(proposal("google_calendar", "apply", parameters)).state.value, "failed"
        )
        self.service._drafts[review["request_id"]]["expires"] = 0
        self.assertEqual(
            self.service(proposal("google_calendar", "apply", parameters)).state.value, "failed"
        )
        self.assertEqual(self.worker.calls, [])

    def test_reservation_is_persisted_before_worker_and_write_failure_skips_send(self):
        self.restore()
        original = self.worker

        def worker(value, cancel):
            self.assertEqual(
                self.service.journal()["operations"][value["operation_id"]]["state"], "claimed"
            )
            return original(value, cancel)

        self.service.worker = worker
        self.perform("create", **form())
        review = self.service.prepare("google", "create", form())
        before = len(self.worker.calls)
        with patch.object(self.service, "_write", side_effect=OSError("disk")):
            self.assertEqual(self.apply(review).state.value, "uncertain")
        self.assertEqual(len(self.worker.calls), before)

    def test_lost_mutation_reply_is_uncertain_and_never_retried(self):
        self.restore()
        self.worker.http["google"].after_send_error = True
        review = self.service.prepare("google", "create", form())
        self.assertEqual(self.apply(review).state.value, "dispatched")
        self.join(self.service)
        self.assertEqual(
            list(self.service.journal()["operations"].values())[-1]["state"], "uncertain"
        )
        self.assertEqual([call[0] for call in self.worker.http["google"].calls], ["POST"])
        self.service.status()
        self.service.drain_audit(lambda *args: None)
        self.assertEqual(len(self.worker.calls), 1)

    def test_cancel_blocks_overlapping_jobs_and_keeps_uncertainty(self):
        self.restore()
        self.worker.block = True
        review = self.service.prepare("google", "list", form())
        self.apply(review)
        self.assertTrue(self.worker.started.wait(1))
        with self.assertRaises(ValueError):
            self.service.prepare("google", "list", form())
        self.service.discard()
        self.join(self.service)
        self.assertFalse(self.service.status()["busy"])
        self.assertEqual(
            list(self.service.journal()["operations"].values())[-1]["state"], "uncertain"
        )
        self.assertEqual(len(self.worker.calls), 1)

    def test_restart_does_not_unlock_vault_or_replay_claims(self):
        self.restore()
        data = self.service.journal()
        last = list(data["operations"])[-1]
        data["operations"][last]["state"] = "claimed"
        self.service.path.write_text(json.dumps(data))
        calls = len(self.vault.calls)
        other = ExternalCalendars(self.root, self.registry, vault=self.vault, worker=self.worker)
        self.addCleanup(other.close)
        self.assertEqual(other.journal()["operations"][last]["state"], "uncertain")
        self.assertFalse(other.status()["accounts"]["google"]["connected"])
        self.assertEqual(len(self.vault.calls), calls)
        self.assertEqual(self.worker.calls, [])

    def test_backup_has_only_metadata_not_tokens_or_page_event_contents(self):
        self.restore()
        self.listing()
        path = LocalBackupService(self.root).create(self.root / "backups" / "synthetic.zip")
        with zipfile.ZipFile(path) as archive:
            raw = archive.read("external-calendars.json").decode()
        for secret in (
            "synthetic-access",
            "synthetic-refresh",
            "synthetic@example.invalid",
            "Texto sintético",
        ):
            self.assertNotIn(secret, raw)
        self.assertIn("confirmed", raw)

    def test_vault_failure_no_plaintext_fallback_and_disconnect_is_local(self):
        self.vault.fail = True
        review = self.service.prepare(
            "google", "connect", {"client_id": "synthetic-client", "writable": True}
        )
        self.apply(review)
        self.join(self.service)
        self.assertFalse(self.service.status()["accounts"]["google"]["connected"])
        self.assertNotIn("synthetic-new-access", self.service.path.read_text())
        self.vault.fail = False
        self.restore()
        before = len(self.worker.calls)
        self.perform("disconnect")
        self.assertNotIn("google", self.vault.items)
        self.assertFalse(self.service.status()["accounts"]["google"]["connected"])
        self.assertEqual(len(self.worker.calls), before)

    def test_dates_dst_ranges_and_read_only_restrictions(self):
        self.assertEqual(event_spec(form())["start"], "2030-01-01T12:00:00Z")
        for values in (
            {**form(), "end": "2030-01-01T08:00"},
            {**form(), "end": "2030-02-01T10:00"},
            {
                **form(),
                "zone": "America/New_York",
                "start": "2030-03-10T02:30",
                "end": "2030-03-10T04:00",
            },
        ):
            with self.assertRaises(ValueError):
                event_spec(values)
        with self.assertRaises(ValueError):
            query_spec({**form(), "end": "2030-03-01T10:00"})
        self.restore(writable=False)
        with self.assertRaises(ValueError):
            self.service.prepare("google", "create", form())

    def test_corruption_is_preserved_and_other_capabilities_can_continue(self):
        self.service.path.write_text("broken")
        self.assertIsNotNone(self.service.status()["configuration_error"])
        with self.assertRaises(ValueError):
            self.service.prepare("google", "restore", {})
        self.assertEqual(self.service.path.read_text(), "broken")
        self.assertEqual(self.vault.calls, [])

    def test_clear_history_and_reset_do_not_remove_credentials_or_replay_effects(self):
        self.restore()
        self.listing()
        review = self.service.prepare("google", "clear_history", {})
        self.assertEqual(self.apply(review).state.value, "confirmed")
        self.assertEqual(self.service.journal()["operations"], {})
        self.service.reset()
        self.assertFalse(self.service.status()["accounts"]["google"]["connected"])
        self.assertIn("google", self.vault.items)
        self.assertEqual(len(self.worker.calls), 1)
