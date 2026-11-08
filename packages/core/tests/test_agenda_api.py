import json
import os
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.agenda import LocalAgenda, wall_stamp
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.local_api import LocalApiServer
from jarvis_core.productivity import ProductivityHub
from jarvis_core.runtime import CoreRuntime
from jarvis_core.tasks import LocalTaskExecutor
from regression_helpers import OfflineCase


class AgendaAPITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        registry = CapabilityRegistry()
        registry.publish(CapabilityStatus("agenda", CapabilityState.READY))
        self.runtime = CoreRuntime(registry)
        self.now = [wall_stamp("2030-01-01T12:00", "UTC")]
        self.inbox = ProductivityHub(self.root, LocalTaskExecutor(self.root / "tasks"))
        self.agenda = LocalAgenda(self.root, self.inbox, clock=lambda: self.now[0])
        self.runtime.register_executor("agenda", self.agenda)
        self.server = LocalApiServer(
            self.runtime, registry, agenda=self.agenda, backups=LocalBackupService(self.root)
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None, token=None):
        request = Request(
            self.server.url + path,
            data=None if payload is None else json.dumps(payload).encode(),
            headers={
                "Authorization": "Bearer " + (self.server.token if token is None else token),
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(request, timeout=3) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def prepare(self, message="água"):
        status, review = self.request(
            "/v1/agenda/parse", {"text": f"criar compromisso {message} em 2 minutos", "zone": "UTC"}
        )
        self.assertEqual(status, 200)
        status, approval = self.request("/v1/agenda/proposals", review)
        self.assertEqual(status, 201)
        return approval

    def confirm(self, approval):
        return self.request(
            f"/v1/note-proposals/{approval['approval_id']}/confirm", {"token": approval["token"]}
        )

    def test_preview_proposal_confirmation_and_audit(self):
        approval = self.prepare()
        self.assertFalse(self.agenda.path.exists())
        status, receipt = self.confirm(approval)
        self.assertEqual(status, 200)
        self.assertEqual(receipt["state"], "confirmed")
        self.assertEqual(len(self.request("/v1/agenda")[1]["items"]), 1)
        self.assertEqual(self.confirm(approval)[0], 422)
        self.assertEqual(self.inbox.read()["items"], {})
        self.assertTrue(self.runtime.recent_activity(10))

    def test_auth_required_for_read_parse_preview_and_discard(self):
        for path, payload in (
            ("/v1/agenda", None),
            ("/v1/agenda/parse", {}),
            ("/v1/agenda/preview", {}),
            ("/v1/agenda/discard", {}),
        ):
            self.assertEqual(self.request(path, payload, token="wrong")[0], 401)
        self.assertFalse(self.agenda.path.exists())

    def test_discard_revokes_approval_and_draft(self):
        approval = self.prepare()
        self.assertEqual(self.request("/v1/agenda/discard", {})[0], 200)
        self.assertEqual(self.confirm(approval)[0], 422)
        self.assertFalse(self.agenda.path.exists())

    def test_restore_invalidates_approval_and_does_not_replay(self):
        self.confirm(self.prepare())
        backups = LocalBackupService(self.root)
        archive = backups.create(self.root / "exports" / "test.zip")
        pending = self.prepare("Outro compromisso")
        self.now[0] += 121
        status, _ = self.request("/v1/backups/restore", {"path": str(archive)})
        self.assertEqual(status, 200)
        self.assertEqual(self.confirm(pending)[0], 422)
        self.assertEqual(self.request("/v1/agenda")[1]["items"][0]["status"], "missed")
        self.assertEqual(self.inbox.read()["items"], {})

    def test_corrupt_agenda_does_not_disable_other_core_routes(self):
        self.agenda.path.write_text("broken", encoding="utf-8")
        self.assertEqual(self.request("/v1/agenda")[0], 422)
        self.assertEqual(self.request("/v1/health")[0], 200)

    def test_malformed_preflight_is_rejected_without_persistence(self):
        for value in ({}, {"action": []}, {"action": "create", "parameters": {"spec": None}}):
            self.assertEqual(self.request("/v1/agenda/preview", value)[0], 422)
        self.assertFalse(self.agenda.path.exists())

    def test_sidecar_starts_with_corrupt_agenda_degraded(self):
        from jarvis_core.projects import ProjectCatalog
        from jarvis_core.server import start_server

        data = self.root / "sidecar"
        workspace = ProjectCatalog(data).workspace()
        (workspace / "agenda.json").write_text("corrupt", encoding="utf-8")
        with patch.dict(os.environ, {"JARVIS_DATA_DIR": str(data)}):
            server = start_server(self.root / "handshake.json")
        self.addCleanup(server.stop)
        self.assertEqual(server._capabilities.status("agenda").state, CapabilityState.DEGRADED)
        self.assertEqual((workspace / "agenda.json").read_text(), "corrupt")
