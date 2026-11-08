import json
import os
from dataclasses import asdict
from http.client import HTTPConnection
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState
from jarvis_core.local_api import LocalApiServer
from jarvis_core.runtime import CoreRuntime
from jarvis_core.vision import LocalVision
from regression_helpers import OfflineCase
from test_vision import FakeVisionClient, png


class VisionAPITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.registry = CapabilityRegistry()
        self.vision = LocalVision(self.root, self.registry)
        self.runtime = CoreRuntime(self.registry)
        self.runtime.register_executor("vision", self.vision)
        self.runtime.register_executor("vision_settings", self.vision)
        self.server = LocalApiServer(
            self.runtime, self.registry, vision=self.vision, backups=LocalBackupService(self.root)
        )
        self.server.start()
        self.addCleanup(self.server.stop)
        self.client = FakeVisionClient()
        stub = patch("jarvis_core.vision.OllamaClient", return_value=self.client)
        self.factory = stub.start()
        self.addCleanup(stub.stop)

    def request(self, path, payload=None, *, token=None, project=None):
        project = self.root.name if project is None else project
        if path == "/v1/vision":
            path += "?project_id=" + project
        if payload is not None:
            payload = {**payload, "project_id": project}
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

    def propose(self, action, **parameters):
        status, approval = self.request("/v1/vision/proposals", {"action": action, **parameters})
        self.assertEqual(status, 201)
        return approval

    def confirm(self, approval):
        return self.request(
            f"/v1/note-proposals/{approval['approval_id']}/confirm", {"token": approval["token"]}
        )

    def enable(self):
        approval = self.propose(
            "save", settings={"enabled": True, "url": "http://127.0.0.1:11434", "model": "visual"}
        )
        self.assertEqual(self.confirm(approval)[1]["state"], "confirmed")

    def preview(self):
        code, review = self.request(
            "/v1/vision/preview", {"png": png(), "prompt": "Pergunta privada", "source": "file"}
        )
        self.assertEqual(code, 200)
        return review

    def test_authentication_required_for_all_visual_routes(self):
        for path, payload in (
            ("/v1/vision", None),
            ("/v1/vision/models", {}),
            ("/v1/vision/preview", {}),
            ("/v1/vision/proposals", {}),
            ("/v1/vision/discard", {}),
        ):
            self.assertEqual(self.request(path, payload, token="wrong")[0], 401)
        self.factory.assert_not_called()

    def test_preferences_require_one_use_confirmation_without_inference(self):
        approval = self.propose(
            "save", settings={"enabled": True, "url": "http://127.0.0.1:11434", "model": "visual"}
        )
        self.assertFalse(self.vision.path.exists())
        self.assertEqual(self.confirm(approval)[1]["state"], "confirmed")
        self.assertEqual(self.confirm(approval)[0], 422)
        self.assertEqual(self.client.sent, [])
        self.assertEqual(self.client.downloaded, [])

    def test_exact_image_flow_has_no_inference_before_confirmation(self):
        self.enable()
        review = self.preview()
        approval = self.propose(
            "analyze", request_id=review["request_id"], payload_hash=review["payload_hash"]
        )
        self.assertEqual(self.client.sent, [])
        self.assertEqual(self.confirm(approval)[1]["state"], "dispatched")
        self.join(self.vision)
        self.assertEqual(self.request("/v1/vision")[1]["result"]["sha256"], review["sha256"])
        self.assertEqual(self.client.sent, [(review["png"], review["prompt"])])
        self.assertEqual(self.confirm(approval)[0], 422)
        audit = json.dumps([asdict(entry) for entry in self.runtime.recent_activity(100)])
        self.assertNotIn(review["prompt"], audit)
        self.assertNotIn(review["png"], audit)

    def test_delayed_cleanup_from_another_project_cannot_discard_review(self):
        self.enable()
        review = self.preview()
        self.assertEqual(self.request("/v1/vision/discard", {}, project="other")[0], 409)
        self.assertEqual(self.request("/v1/vision", project="other")[0], 409)
        approval = self.propose(
            "analyze", request_id=review["request_id"], payload_hash=review["payload_hash"]
        )
        self.assertEqual(self.request("/v1/vision/discard", {})[0], 200)
        self.assertEqual(self.confirm(approval)[0], 422)
        self.assertEqual(self.client.sent, [])

    def test_backup_has_preferences_only_and_restore_revokes_pending_analysis(self):
        self.enable()
        review = self.preview()
        approval = self.propose(
            "analyze", request_id=review["request_id"], payload_hash=review["payload_hash"]
        )
        backups = LocalBackupService(self.root)
        archive = backups.create(self.root / "exports" / "vision.zip")
        self.assertEqual(backups.preview(archive)["files"], ["manifest.json", "vision.json"])
        self.assertEqual(self.request("/v1/backups/restore", {"path": str(archive)})[0], 200)
        self.assertEqual(self.confirm(approval)[0], 422)
        self.assertIsNone(self.vision.status()["result"])
        self.assertEqual(self.client.sent, [])

    def test_active_work_blocks_restore_until_cancelled_and_settled(self):
        self.enable()
        review = self.preview()
        self.client.block = True
        approval = self.propose(
            "analyze", request_id=review["request_id"], payload_hash=review["payload_hash"]
        )
        self.confirm(approval)
        self.assertTrue(self.client.started.wait(2))
        self.assertEqual(
            self.request("/v1/backups/restore", {"path": str(self.root / "missing.zip")})[0], 409
        )
        self.request("/v1/vision/discard", {})
        self.client.release.set()
        self.join(self.vision)
        self.assertIsNone(self.request("/v1/vision")[1]["result"])

    def test_larger_body_is_allowed_only_for_bounded_visual_preview(self):
        self.enable()
        invalid_image = "x" * 70_000
        self.assertEqual(
            self.request(
                "/v1/vision/preview", {"png": invalid_image, "prompt": "Pergunta", "source": "file"}
            )[0],
            422,
        )
        # Reject oversized Content-Length before uploading: avoids a client-side
        # broken pipe racing the server's early 413 on Windows/Linux.
        for route, length in (
            ("/v1/vision/proposals", 70_000),
            ("/v1/vision/preview", 1024 * 1024 + 1),
        ):
            connection = HTTPConnection(
                "127.0.0.1", self.server._server.server_address[1], timeout=3
            )
            try:
                connection.request(
                    "POST",
                    route,
                    body=b"",
                    headers={
                        "Content-Length": str(length),
                        "Authorization": "Bearer " + self.server.token,
                    },
                )
                response = connection.getresponse()
                self.assertEqual(response.status, 413)
                response.read()
            finally:
                connection.close()
        self.assertEqual(self.client.sent, [])

    def test_corrupt_vision_configuration_does_not_block_sidecar_startup(self):
        from jarvis_core.projects import ProjectCatalog
        from jarvis_core.server import start_server

        data = self.root / "sidecar"
        workspace = ProjectCatalog(data).workspace()
        (workspace / "vision.json").write_text("corrupt", encoding="utf-8")
        with patch.dict(os.environ, {"JARVIS_DATA_DIR": str(data)}):
            server = start_server(self.root / "handshake.json")
        self.addCleanup(server.stop)
        self.assertEqual(server._capabilities.status("vision").state, CapabilityState.DEGRADED)
        self.assertEqual((workspace / "vision.json").read_text(), "corrupt")
