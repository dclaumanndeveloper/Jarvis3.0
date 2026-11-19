import copy
import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.identity import DEFAULT, IdentityStore
from jarvis_core.local_api import LocalApiServer
from jarvis_core.projects import ProjectCatalog
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from regression_helpers import OfflineCase


class IdentityAPITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.data = self.root / "dados"
        self.data.mkdir()
        self.store = IdentityStore(self.data)
        registry = CapabilityRegistry()
        registry.publish(CapabilityStatus("identity", CapabilityState.READY))
        self.runtime = CoreRuntime(registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3"))
        self.runtime.register_executor("identity", self.store)
        self.projects = ProjectCatalog(self.root / "projetos")
        self.other = self.projects.create("Outro")
        self.server = LocalApiServer(self.runtime, registry, identity=self.store, backups=LocalBackupService(self.root), projects=self.projects)
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None, token=True, raw=False):
        body = None if payload is None else json.dumps(payload if raw else {**payload, "project_id": self.root.name}).encode()
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + self.server.token
        try:
            with urlopen(Request(self.server.url + path, data=body, headers=headers), timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def review(self, **overrides):
        identity = copy.deepcopy(DEFAULT)
        identity.update(overrides)
        return self.request("/v1/identity/preview", {"action": "save", "identity": identity})

    def approval(self, **overrides):
        code, review = self.review(**overrides)
        self.assertEqual(code, 200, review)
        code, approval = self.request("/v1/identity/proposals", {k: review[k] for k in ("request_id", "payload_hash")})
        self.assertEqual(code, 201, approval)
        return review, approval

    def confirm(self, approval):
        return self.request(f"/v1/note-proposals/{approval['approval_id']}/confirm", {"token": approval["token"]})

    def test_status_review_approval_and_a_single_confirmation(self):
        code, status = self.request("/v1/identity")
        self.assertEqual((code, status["identity"]["name"], status["saved"]), (200, "Jarvis", False))
        self.assertIn("não são sentimentos", status["statement"])
        _, approval = self.approval(name="Ana")
        self.assertIn("Ana", approval["proposal"]["summary"])
        self.assertFalse((self.data / "identity.json").exists(), "an approval request writes nothing")
        code, result = self.confirm(approval)
        self.assertEqual((code, result["state"]), (200, "confirmed"), result)
        self.assertEqual(self.request("/v1/identity")[1]["identity"]["name"], "Ana")
        self.assertNotEqual(self.confirm(approval)[0], 200, "an approval is single use")

    def test_bad_input_missing_auth_and_unchanged_reviews_are_refused(self):
        self.assertEqual(self.review(tone="alegre")[0], 422)
        self.assertEqual(self.review()[0], 422, "nothing changed")
        self.assertEqual(self.request("/v1/identity", token=False)[0], 401)
        self.assertEqual(self.request("/v1/identity/preview", {"action": "save"}, token=False)[0], 401)
        self.assertEqual(self.request("/v1/identity/proposals", {"request_id": "x", "payload_hash": "y"})[0], 422)

    def test_discard_and_a_project_switch_revoke_pending_approvals(self):
        _, approval = self.approval(name="Ana")
        self.assertEqual(self.request("/v1/identity/discard", {})[0], 200)
        self.assertGreaterEqual(self.confirm(approval)[0], 400)
        _, approval = self.approval(name="Beto")
        code, _ = self.request("/v1/projects/activate", {"project_id": self.other.id}, raw=True)
        self.assertEqual(code, 200)
        self.assertGreaterEqual(self.confirm(approval)[0], 400)
        self.assertFalse((self.data / "identity.json").exists())
