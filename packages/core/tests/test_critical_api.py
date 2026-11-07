import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from regression_helpers import OfflineCase, proposal
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.local_api import LocalApiServer
from jarvis_core.memory import LocalMemoryIndex
from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.runtime import CoreRuntime
from jarvis_core.semantic_memory import SemanticMemory
from jarvis_core.tasks import LocalTaskExecutor


class CriticalAPIRegressionTests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        registry = CapabilityRegistry(["semantic"])
        registry.publish(CapabilityStatus("semantic", CapabilityState.READY))
        self.runtime = CoreRuntime(registry)
        self.notes = LocalNoteExecutor(self.root / "notes")
        self.tasks = LocalTaskExecutor(self.root / "tasks")
        self.memory = LocalMemoryIndex(self.root / "memory.sqlite3")
        self.semantic = SemanticMemory(self.root, self.memory)
        self.runtime.register_executor("semantic", self.semantic)
        self.server = LocalApiServer(
            self.runtime,
            registry,
            notes=self.notes,
            tasks=self.tasks,
            memory=self.memory,
            semantic=self.semantic,
            backups=LocalBackupService(self.root),
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None, token=None):
        headers = {
            "Authorization": "Bearer " + (self.server.token if token is None else token),
            "Content-Type": "application/json",
        }
        request = Request(
            self.server.url + path,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers=headers,
        )
        try:
            with urlopen(request, timeout=3) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_setting_is_not_persisted_until_one_use_confirmation(self):
        settings = {"enabled": True, "model": "embed", "url": "http://127.0.0.1:11434"}
        status, review = self.request(
            "/v1/semantic/proposals", {"action": "save", "settings": settings}
        )
        self.assertEqual(status, 201)
        self.assertFalse(self.semantic.path.exists())
        path = f"/v1/note-proposals/{review['approval_id']}/confirm"
        status, _ = self.request(path, {"token": review["token"]})
        self.assertEqual(status, 200)
        self.assertEqual(self.semantic.settings(), settings)
        self.assertEqual(self.request(path, {"token": review["token"]})[0], 422)

    def test_invalid_authentication_cannot_read_or_prepare_preferences(self):
        self.assertEqual(self.request("/v1/semantic", token="wrong")[0], 401)
        self.assertEqual(
            self.request("/v1/semantic/proposals", {"action": "clear"}, token="wrong")[0], 401
        )
        self.assertFalse(self.semantic.path.exists())

    def test_discard_revokes_prepared_action(self):
        _, review = self.request("/v1/semantic/proposals", {"action": "clear"})
        self.assertEqual(self.request("/v1/semantic/discard", {})[0], 200)
        path = f"/v1/note-proposals/{review['approval_id']}/confirm"
        self.assertEqual(self.request(path, {"token": review["token"]})[0], 422)

    def test_active_semantic_job_blocks_backup_creation_and_restore(self):
        with self.semantic._lock:
            self.semantic._busy = True
        try:
            self.assertEqual(self.request("/v1/backups", {})[0], 409)
            self.assertEqual(
                self.request("/v1/backups/restore", {"path": str(self.root / "absent.zip")})[0], 409
            )
        finally:
            with self.semantic._lock:
                self.semantic._busy = False

    def test_excluded_entry_cannot_be_sent_using_an_old_preview(self):
        self.semantic(
            proposal(
                "semantic",
                "save",
                {"settings": {"enabled": True, "model": "embed", "url": "http://127.0.0.1:11434"}},
            )
        )
        note = proposal("notes", "create", {"content": "Somente dados fictícios"})
        self.notes(note)
        identifier = "note:" + note.id
        with patch("jarvis_core.semantic_memory.OllamaClient") as client:
            client.return_value.model_identity.return_value = {
                "name": "embed:latest",
                "digest": "a" * 64,
            }
            status, preview = self.request(
                "/v1/semantic/preview", {"action": "build", "entry_ids": [identifier]}
            )
            self.assertEqual(status, 200)
            _, review = self.request(
                "/v1/semantic/proposals",
                {
                    "action": "build",
                    "request_id": preview["request_id"],
                    "payload_hash": preview["payload_hash"],
                },
            )
            self.memory.exclude(identifier)
            _, receipt = self.request(
                f"/v1/note-proposals/{review['approval_id']}/confirm", {"token": review["token"]}
            )
            self.assertEqual(receipt["state"], "failed")
            client.return_value.embed.assert_not_called()
