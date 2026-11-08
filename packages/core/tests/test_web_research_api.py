import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.local_api import LocalApiServer
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from jarvis_core.web_research import WebResearch
from regression_helpers import OfflineCase
from test_web_research import FakeResearch


class ResearchAPITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.registry, self.fake = CapabilityRegistry(), FakeResearch()
        self.service = WebResearch(self.root, self.registry, worker=self.fake)
        self.runtime = CoreRuntime(
            self.registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        self.runtime.register_executor("research", self.service)
        self.runtime.register_executor("research_settings", self.service)
        self.server = LocalApiServer(
            self.runtime,
            self.registry,
            research=self.service,
            backups=LocalBackupService(self.root),
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None, *, project=None, token=None, headers_only=False):
        project = self.root.name if project is None else project
        if path == "/v1/research":
            path += "?project_id=" + project
        request = Request(
            self.server.url + path,
            data=None
            if payload is None
            else b""
            if headers_only
            else json.dumps({**payload, "project_id": project}).encode(),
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
        code, result = self.request("/v1/research/proposals", {"action": action, **parameters})
        self.assertEqual(code, 201, result)
        return result

    def confirm(self, approval, token=None):
        return self.request(
            f"/v1/note-proposals/{approval['approval_id']}/confirm",
            {"token": approval["token"] if token is None else token},
        )

    def enable(self):
        approval = self.propose(
            "save", settings={"enabled": True, "endpoint": "https://search.example.org/search"}
        )
        self.assertEqual(self.confirm(approval)[1]["state"], "confirmed")

    def prepare(self):
        code, result = self.request(
            "/v1/research/preview", {"kind": "search", "value": "consulta sintética privada"}
        )
        self.assertEqual(code, 200)
        return self.propose(
            "fetch", request_id=result["request_id"], payload_hash=result["payload_hash"]
        )

    def test_auth_and_project_required_on_every_route(self):
        for path, payload in (
            ("/v1/research", None),
            ("/v1/research/preview", {}),
            ("/v1/research/proposals", {}),
            ("/v1/research/discard", {}),
        ):
            # Authentication precedes body parsing. An unread POST body can
            # cause a TCP reset on Windows after the server's early 401.
            self.assertEqual(self.request(path, payload, token="wrong", headers_only=True)[0], 401)
            self.assertEqual(self.request(path, payload, project="other")[0], 409)
        self.assertEqual(self.fake.calls, [])

    def test_settings_and_exact_request_require_separate_confirmations(self):
        self.assertFalse(self.request("/v1/research")[1]["settings"]["enabled"])
        self.enable()
        approval = self.prepare()
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(self.confirm(approval, "wrong")[0], 422)
        self.assertEqual(self.confirm(approval)[1]["state"], "dispatched")
        self.join(self.service)
        code, result = self.request("/v1/research")
        self.assertEqual(code, 200)
        self.assertEqual(result["state"], "ready")
        self.assertEqual(len(result["result"]["sources"]), 1)
        self.assertEqual(self.confirm(approval)[0], 422)
        self.assertEqual(len(self.fake.calls), 1)
        self.service.drain_audit(self.runtime.record_scheduled_effect)
        self.assertNotIn("consulta sintética privada", repr(self.runtime.recent_activity()))
        self.assertEqual(self.runtime.recent_messages(), ())

    def test_discard_revokes_native_approval_and_pending_nonce(self):
        self.enable()
        approval = self.prepare()
        self.assertEqual(self.request("/v1/research/discard", {})[0], 200)
        self.assertEqual(self.confirm(approval)[0], 422)
        self.assertEqual(self.service._pending, {})
        self.assertEqual(self.fake.calls, [])
        self.assertTrue(any(item.state == "invalidated" for item in self.runtime.recent_activity()))

    def test_restore_revokes_review_and_keeps_only_preferences(self):
        self.enable()
        _, backup = self.request("/v1/backups", {})
        approval = self.prepare()
        code, result = self.request("/v1/backups/restore", {"path": backup["path"]})
        self.assertEqual(code, 200, result)
        self.assertEqual(self.confirm(approval)[0], 422)
        self.assertIsNone(self.service.status()["result"])
        self.assertEqual(self.fake.calls, [])

    def test_live_cancel_does_not_repeat_and_restore_waits(self):
        self.enable()
        _, backup = self.request("/v1/backups", {})
        self.fake.block = True
        self.confirm(self.prepare())
        self.assertTrue(self.fake.started.wait(2))
        self.assertEqual(self.request("/v1/backups/restore", {"path": backup["path"]})[0], 409)
        self.assertEqual(self.request("/v1/research/discard", {}, project="other")[0], 409)
        self.assertTrue(self.service.status()["busy"])
        self.assertEqual(self.request("/v1/research/discard", {})[0], 200)
        self.join(self.service)
        self.assertEqual(len(self.fake.calls), 1)
        self.assertIsNone(self.service.status()["result"])

    def test_bad_urls_and_missing_configuration_do_not_call_worker(self):
        self.assertEqual(
            self.request("/v1/research/preview", {"kind": "read", "value": "https://example.org"})[
                0
            ],
            422,
        )
        self.enable()
        for url in (
            "https://127.0.0.1",
            "http://example.org",
            "file:///tmp/data",
            "https://example.org:9000",
        ):
            self.assertEqual(
                self.request("/v1/research/preview", {"kind": "read", "value": url})[0], 422
            )
        self.assertEqual(self.fake.calls, [])
