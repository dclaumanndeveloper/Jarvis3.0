import json
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.local_api import LocalApiServer
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from jarvis_core.web_research import WebResearch
from regression_helpers import OfflineCase
from test_research_synthesis import IDENTITY, QUOTE, FakeAI, FakeSynthesis
from test_web_research import FakeResearch


class SynthesisAPITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.registry, self.ai, self.fake = CapabilityRegistry(), FakeAI(), FakeSynthesis()
        self.fetch = FakeResearch()

        def fetch(request, cancel):
            output = self.fetch(request, cancel)
            if request["kind"] == "read":
                output["result"]["sources"][0].update(
                    url=request["value"], text=QUOTE + " Fonte sem ferramentas."
                )
            return output

        self.service = WebResearch(
            self.root, self.registry, worker=fetch, local_ai=self.ai, synthesis_worker=self.fake
        )
        self.runtime = CoreRuntime(
            self.registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        for capability in ("research", "research_settings", "research_synthesis"):
            self.runtime.register_executor(capability, self.service)
        self.server = LocalApiServer(
            self.runtime,
            self.registry,
            research=self.service,
            backups=LocalBackupService(self.root),
        )
        self.server.start()
        self.addCleanup(self.server.stop)
        client = patch("jarvis_core.web_research.OllamaClient")
        self.metadata = client.start()
        self.metadata.return_value.text_identity.return_value = dict(IDENTITY)
        self.addCleanup(client.stop)
        self.assertEqual(
            self.confirm(self.propose("save", settings={"enabled": True, "endpoint": ""}))[1][
                "state"
            ],
            "confirmed",
        )

    def request(self, path, payload=None, project=None, invalid_auth=False):
        project = self.root.name if project is None else project
        if path == "/v1/research":
            path += "?project_id=" + project
        body = (
            None
            if payload is None
            else b""
            if invalid_auth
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

    def propose(self, action, **parameters):
        code, result = self.request("/v1/research/proposals", {"action": action, **parameters})
        self.assertEqual(code, 201, result)
        return result

    def confirm(self, approval):
        return self.request(
            f"/v1/note-proposals/{approval['approval_id']}/confirm", {"token": approval["token"]}
        )

    def read(self, url="https://example.org/source"):
        code, review = self.request("/v1/research/preview", {"kind": "read", "value": url})
        self.assertEqual(code, 200)
        self.confirm(
            self.propose(
                "fetch", request_id=review["request_id"], payload_hash=review["payload_hash"]
            )
        )
        self.join(self.service)
        return self.request("/v1/research")[1]["read_sources"][-1]["source_id"]

    def review(self, identifier):
        code, result = self.request(
            "/v1/research/synthesis-preview",
            {"source_ids": [identifier], "question": "Pergunta privada de teste"},
        )
        self.assertEqual(code, 200, result)
        return self.propose(
            "synthesize", request_id=result["request_id"], payload_hash=result["payload_hash"]
        )

    def test_new_route_requires_auth_project_and_eligible_reads(self):
        path = "/v1/research/synthesis-preview"
        self.assertEqual(self.request(path, {}, invalid_auth=True)[0], 401)
        self.assertEqual(self.request(path, {}, project="other")[0], 409)
        self.assertEqual(self.request(path, {"source_ids": ["fake"], "question": "x"})[0], 422)
        self.assertEqual(self.fake.calls, [])
        self.metadata.assert_not_called()

    def test_review_has_no_inference_and_confirmation_used_once(self):
        identifier = self.read()
        approval = self.review(identifier)
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(self.confirm(approval)[1]["state"], "dispatched")
        self.join(self.service)
        status = self.request("/v1/research")[1]
        self.assertEqual(status["synthesis"]["sources"][0]["source_id"], identifier)
        self.assertEqual(self.confirm(approval)[0], 422)
        self.assertEqual(len(self.fake.calls), 1)
        self.assertEqual(self.runtime.recent_messages(), ())
        self.service.drain_audit(self.runtime.record_scheduled_effect)
        self.assertNotIn("Pergunta privada", repr(self.runtime.recent_activity()))
        self.assertNotIn(QUOTE, repr(self.runtime.recent_activity()))

    def test_discard_preview_keeps_sources_but_revokes_consent(self):
        identifier = self.read()
        approval = self.review(identifier)
        self.assertEqual(self.request("/v1/research/discard", {"keep_sources": True})[0], 200)
        self.assertEqual(self.confirm(approval)[0], 422)
        self.assertEqual(len(self.request("/v1/research")[1]["read_sources"]), 1)
        self.assertEqual(self.fake.calls, [])

    def test_restore_and_restart_never_resume_sources_or_synthesis(self):
        identifier = self.read()
        _, backup = self.request("/v1/backups", {})
        approval = self.review(identifier)
        self.assertEqual(self.request("/v1/backups/restore", {"path": backup["path"]})[0], 200)
        self.assertEqual(self.confirm(approval)[0], 422)
        self.assertEqual(self.request("/v1/research")[1]["read_sources"], [])
        self.assertIsNone(self.service.status()["synthesis"])
        self.assertEqual(self.fake.calls, [])

    def test_pool_limited_to_five_and_evicted_source_not_eligible(self):
        old = self.read("https://example.org/0")
        for i in range(1, 6):
            self.read(f"https://example.org/{i}")
        self.assertEqual(len(self.service.status()["read_sources"]), 5)
        self.assertEqual(
            self.request("/v1/research/synthesis-preview", {"source_ids": [old], "question": "x"})[
                0
            ],
            422,
        )

    def test_cancel_active_synthesis_keeps_sources_and_wrong_project_cannot_cancel(self):
        identifier = self.read()
        self.fake.block = True
        self.confirm(self.review(identifier))
        self.assertTrue(self.fake.started.wait(2))
        self.assertEqual(self.request("/v1/research/discard", {}, project="other")[0], 409)
        self.assertTrue(self.service.status()["busy"])
        self.assertEqual(self.request("/v1/research/discard", {"keep_sources": True})[0], 200)
        self.join(self.service)
        self.assertIsNone(self.service.status()["synthesis"])
        self.assertEqual(len(self.service.status()["read_sources"]), 1)
        self.assertEqual(len(self.fake.calls), 1)

    def test_the_route_accepts_a_local_llama_profile_and_refuses_cloud_ones(self):
        from test_developer_llama import CLOUD, LLAMA, FakeProfiles

        catalog = FakeProfiles(LLAMA, CLOUD)
        self.server = LocalApiServer(
            self.runtime,
            self.registry,
            research=self.service,
            backups=LocalBackupService(self.root),
            ai_providers=catalog,
        )
        self.server.start()
        self.addCleanup(self.server.stop)
        self.assertEqual(
            [item["id"] for item in self.request("/v1/research")[1]["llama_profiles"]],
            [LLAMA["id"]],
        )
        identifier = self.read()
        path = "/v1/research/synthesis-preview"
        base = {"source_ids": [identifier], "question": "Pergunta privada de teste"}
        with patch("jarvis_core.edit_model.llama_identity", return_value="llama_cpp:fake.gguf"):
            code, review = self.request(path, {**base, "profile_id": LLAMA["id"]})
        self.assertEqual((code, review["engine"], review["destination"]), (200, "llama_cpp", LLAMA["url"]))
        code, refused = self.request(path, {**base, "profile_id": CLOUD["id"]})
        self.assertEqual(code, 422)
        self.assertEqual(self.request(path, {**base, "profile_id": "e" * 32})[0], 422)
        self.assertEqual(self.fake.calls, [], "reviews send nothing")
        self.assertEqual(self.request("/v1/research/discard", {})[0], 200)
