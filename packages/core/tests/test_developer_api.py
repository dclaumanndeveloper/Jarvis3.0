import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.developer import DeveloperMode
from jarvis_core.local_api import LocalApiServer
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from test_developer import DeveloperCase, sh


class DeveloperAPITests(DeveloperCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.registry = CapabilityRegistry()
        self.registry.publish(CapabilityStatus("developer", CapabilityState.READY))
        self.runtime = CoreRuntime(self.registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3"))
        self.runtime.register_executor("developer", self.mode)
        self.server = LocalApiServer(self.runtime, self.registry, developer=self.mode, backups=LocalBackupService(self.root))
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None, token=True):
        body = None if payload is None else json.dumps({**payload, "project_id": self.root.name}).encode()
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + self.server.token
        try:
            with urlopen(Request(self.server.url + path, data=body, headers=headers), timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def confirm(self, approval):
        return self.request(f"/v1/note-proposals/{approval['approval_id']}/confirm", {"token": approval["token"]})

    def test_status_review_approval_and_a_single_confirmation(self):
        code, status = self.request("/v1/developer")
        self.assertEqual((code, status["git_ready"], status["sessions"]), (200, True, []))
        code, review = self.request("/v1/developer/preview", {"action": "prepare", "repository": str(self.repo)})
        self.assertEqual(code, 200, review)
        self.assertFalse(Path(review["preview"]["worktree"]).exists(), "a review creates nothing")
        code, approval = self.request("/v1/developer/proposals", {k: review[k] for k in ("request_id", "payload_hash")})
        self.assertEqual(code, 201, approval)
        self.assertIn(review["preview"]["branch"], approval["proposal"]["summary"])
        self.assertFalse(Path(review["preview"]["worktree"]).exists(), "an approval request creates nothing")
        code, result = self.confirm(approval)
        self.assertEqual(code, 200, result)
        self.assertEqual(result["state"], "confirmed")
        copy = Path(review["preview"]["worktree"])
        self.assertEqual(sh("rev-parse", "HEAD", cwd=copy), self.base)
        code, status = self.request("/v1/developer")
        self.assertEqual([item["id"] for item in status["sessions"]], [review["preview"]["id"]])
        again_code, _ = self.confirm(approval)
        self.assertNotEqual(again_code, 200, "an approval is single use")
        self.assertEqual(len(status["sessions"]), 1)

    def test_bad_repositories_reviews_and_missing_auth_are_refused(self):
        code, body = self.request("/v1/developer/preview", {"action": "prepare", "repository": str(self.root / "nao-existe")})
        self.assertEqual(code, 422)
        self.assertNotIn(str(self.root), json.dumps(body))
        code, _ = self.request("/v1/developer/proposals", {"request_id": "x", "payload_hash": "y"})
        self.assertEqual(code, 422)
        self.assertEqual(self.request("/v1/developer", token=False)[0], 401)
        self.assertEqual(self.request("/v1/developer/preview", {"action": "prepare"}, token=False)[0], 401)
        self.assertFalse((self.data / "developer_worktrees").exists())

    def test_discard_revokes_pending_reviews_and_approvals(self):
        _, review = self.request("/v1/developer/preview", {"action": "prepare", "repository": str(self.repo)})
        _, approval = self.request("/v1/developer/proposals", {k: review[k] for k in ("request_id", "payload_hash")})
        code, _ = self.request("/v1/developer/discard", {})
        self.assertEqual(code, 200)
        code, body = self.confirm(approval)
        self.assertNotEqual(code, 200)
        self.assertFalse(Path(review["preview"]["worktree"]).exists())
        code, _ = self.request("/v1/developer/proposals", {k: review[k] for k in ("request_id", "payload_hash")})
        self.assertEqual(code, 422)
