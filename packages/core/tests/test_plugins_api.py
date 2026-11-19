import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.local_api import LocalApiServer
from jarvis_core.plugins import PluginCatalog
from jarvis_core.projects import ProjectCatalog
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from regression_helpers import OfflineCase
from test_plugins import GOOD


class PluginsAPITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.data = self.root / "dados"
        (self.data / "plugins").mkdir(parents=True)
        (self.data / "plugins" / "clima.py").write_text(GOOD, encoding="utf-8")
        self.catalog = PluginCatalog(self.data)
        registry = CapabilityRegistry()
        registry.publish(CapabilityStatus("plugins", CapabilityState.READY))
        self.runtime = CoreRuntime(registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3"))
        self.runtime.register_executor("plugins", self.catalog)
        self.projects = ProjectCatalog(self.root / "projetos")
        self.other = self.projects.create("Outro")
        self.server = LocalApiServer(
            self.runtime, registry, plugins=self.catalog, backups=LocalBackupService(self.root), projects=self.projects
        )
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

    def approval(self, action="approve", name="clima"):
        code, review = self.request("/v1/plugins/preview", {"action": action, "name": name})
        self.assertEqual(code, 200, review)
        code, approval = self.request("/v1/plugins/proposals", {k: review[k] for k in ("request_id", "payload_hash")})
        self.assertEqual(code, 201, approval)
        return review, approval

    def confirm(self, approval):
        return self.request(f"/v1/note-proposals/{approval['approval_id']}/confirm", {"token": approval["token"]})

    def test_status_review_approval_and_a_single_confirmation(self):
        code, status = self.request("/v1/plugins")
        self.assertEqual((code, status["plugins"][0]["state"]), (200, "new"))
        review, approval = self.approval()
        self.assertIn("aprovar o plugin clima", approval["proposal"]["summary"])
        self.assertEqual(self.request("/v1/plugins")[1]["plugins"][0]["state"], "new", "approval request changes nothing")
        code, result = self.confirm(approval)
        self.assertEqual((code, result["state"]), (200, "confirmed"), result)
        self.assertEqual(self.request("/v1/plugins")[1]["plugins"][0]["state"], "approved")
        self.assertGreaterEqual(self.confirm(approval)[0], 400)
        review, approval = self.approval("revoke")
        self.assertEqual(self.confirm(approval)[1]["state"], "confirmed")
        self.assertEqual(self.request("/v1/plugins")[1]["plugins"][0]["state"], "new")

    def test_bad_requests_and_missing_token(self):
        code, body = self.request("/v1/plugins/preview", {"action": "approve", "name": "nao_existe"})
        self.assertEqual(code, 422)
        self.assertIn("message", body)
        self.assertEqual(self.request("/v1/plugins", token=False)[0], 401)
        self.assertEqual(self.request("/v1/plugins/preview", {"action": "approve", "name": "clima"}, token=False)[0], 401)
        self.assertEqual(self.request("/v1/plugins/proposals", {"request_id": "x", "payload_hash": "y"})[0], 422)

    def test_discard_revokes_pending_approvals(self):
        _, approval = self.approval()
        self.assertEqual(self.request("/v1/plugins/discard", {})[0], 200)
        self.assertGreaterEqual(self.confirm(approval)[0], 400)
        self.assertEqual(self.request("/v1/plugins")[1]["plugins"][0]["state"], "new")

    def test_switching_project_revokes_a_pending_plugin_approval(self):
        _, approval = self.approval()
        code, _ = self.request("/v1/projects/activate", {"project_id": self.other.id}, raw=True)
        self.assertEqual(code, 200)
        self.assertGreaterEqual(self.confirm(approval)[0], 400)
        self.assertEqual(self.request("/v1/plugins")[1]["plugins"][0]["state"], "new")

    def test_a_draft_is_reviewed_confirmed_once_and_stays_out_of_the_plugin_catalog(self):
        manifest = {"name": "Novo", "commands": [{"name": "faz", "description": "d", "parameters": []}]}
        code, review = self.request("/v1/plugins/preview", {"action": "draft", "file": "novo", "manifest": manifest})
        self.assertEqual(code, 200, review)
        self.assertEqual(review["preview"]["kind"], "draft")
        self.assertFalse((self.data / "plugin_drafts").exists(), "a review creates nothing")
        code, approval = self.request("/v1/plugins/proposals", {k: review[k] for k in ("request_id", "payload_hash")})
        self.assertEqual(code, 201, approval)
        self.assertIn("novo.py", approval["proposal"]["summary"])
        code, result = self.confirm(approval)
        self.assertEqual((code, result["state"]), (200, "confirmed"), result)
        self.assertTrue((self.data / "plugin_drafts" / "novo.py").is_file())
        status = self.request("/v1/plugins")[1]
        self.assertEqual([item["id"] for item in status["drafts"]], ["novo"])
        self.assertEqual([item["id"] for item in status["plugins"]], ["clima"], "drafts are not loaded as plugins")
        self.assertNotEqual(self.confirm(approval)[0], 200, "an approval is single use")
        self.assertEqual(self.request("/v1/plugins/preview", {"action": "draft", "file": "novo", "manifest": manifest})[0], 422)
        self.assertEqual(self.request("/v1/plugins/preview", {"action": "draft", "file": "x", "manifest": {"commands": "x"}})[0], 422)
