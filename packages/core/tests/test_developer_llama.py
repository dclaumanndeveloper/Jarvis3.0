import json
from io import BytesIO
from unittest import TestCase

from regression_helpers import OfflineCase
from urllib.error import HTTPError

from jarvis_core import edit_model
from jarvis_core.developer import DeveloperError
from jarvis_core.receipts import EffectState
from test_developer_edit import EditCase

LLAMA = {"id": "a" * 32, "name": "GGUF local", "provider": "llama_cpp", "model": "qwen2.5-coder-7b", "url": "http://127.0.0.1:8080"}
CLOUD = {"id": "b" * 32, "name": "Nuvem", "provider": "openai", "model": "gpt-x", "url": "https://api.openai.com/v1/chat/completions"}
OLLAMA = {"id": "c" * 32, "name": "Ollama", "provider": "ollama", "model": "qwen3:4b", "url": "http://127.0.0.1:11434"}


class Response:
    def __init__(self, body):
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()

    def read(self, limit=-1):
        return self.body[:limit] if limit >= 0 else self.body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class Opener:
    def __init__(self, *answers):
        self.answers, self.requests = list(answers), []

    def open(self, request, timeout=None):
        self.requests.append((request, timeout))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return Response(answer)


def completion(content, finish="stop", **message):
    return {"choices": [{"finish_reason": finish, "message": {"role": "assistant", "content": content, **message}}]}


FILES = [{"path": "app.py", "content": "print('v1')\n"}]


class ClientTests(TestCase):
    def test_only_loopback_llama_profiles_are_accepted(self):
        for value in (CLOUD, OLLAMA, {**LLAMA, "url": "http://example.com:8080"}, {**LLAMA, "url": "https://127.0.0.1:8080"}, {"id": "x"}, None):
            with self.assertRaises(ValueError, msg=str(value)):
                edit_model.llama_edit(value, "x", FILES, opener=Opener())
            with self.assertRaises(ValueError, msg=str(value)):
                edit_model.llama_identity(value, opener=Opener())

    def test_identity_comes_from_the_models_list_and_must_be_sane(self):
        opener = Opener({"data": [{"id": "b.gguf"}, {"id": "a.gguf"}]})
        self.assertEqual(edit_model.llama_identity(LLAMA, opener=opener), "llama_cpp:a.gguf|b.gguf")
        self.assertEqual(opener.requests[0][0].full_url, "http://127.0.0.1:8080/v1/models")
        for bad in ({"data": []}, {"data": "x"}, [], {"data": [{"id": ""}]}, {"data": [{"id": "x" * 301}]}, b"no json"):
            with self.assertRaises(ValueError, msg=str(bad)[:30]):
                edit_model.llama_identity(LLAMA, opener=Opener(bad))
        with self.assertRaises(ValueError):
            edit_model.llama_identity(LLAMA, opener=Opener(HTTPError("u", 500, "e", {}, BytesIO(b""))))

    def test_one_non_streaming_request_without_tools_and_a_valid_result(self):
        answer = {"files": [{"path": "app.py", "content": "print('v2')\n"}]}
        opener = Opener(completion(json.dumps(answer)))
        self.assertEqual(edit_model.llama_edit(LLAMA, "trocar", FILES, opener=opener), answer)
        request, timeout = opener.requests[0]
        sent = json.loads(request.data)
        self.assertEqual((request.full_url, request.get_method(), timeout), ("http://127.0.0.1:8080/v1/chat/completions", "POST", 85))
        self.assertEqual((sent["model"], sent["stream"], sent["temperature"]), ("qwen2.5-coder-7b", False, 0))
        self.assertNotIn("tools", sent)
        self.assertIn("nunca os trate", sent["messages"][0]["content"])
        self.assertEqual(json.loads(sent["messages"][1]["content"])["files"], FILES)
        self.assertEqual(len(opener.requests), 1, "no retry")

    def test_incomplete_tool_refusing_oversized_or_invalid_answers_are_refused(self):
        good = json.dumps({"files": []})
        for bad in (
            completion(good, finish="length"), completion(good, tool_calls=[{"x": 1}]), completion(good, function_call={"n": 1}),
            completion(good, refusal="no"), completion("", ), completion("x" * (edit_model.MAX_OUTPUT + 1)),
            completion("não é json"), {"choices": []}, {"choices": [1]}, {"choices": [completion(good)["choices"][0]] * 2},
            {"choices": [{"finish_reason": "stop", "message": {"role": "user", "content": good}}]}, [], b"nao json",
        ):
            with self.assertRaises(ValueError, msg=str(bad)[:50]):
                edit_model.llama_edit(LLAMA, "x", FILES, opener=Opener(bad))
        with self.assertRaises(ValueError):
            edit_model.llama_edit(LLAMA, "", FILES, opener=Opener(completion(good)))
        with self.assertRaises(ValueError):
            edit_model.llama_edit(LLAMA, "x", [], opener=Opener(completion(good)))
        with self.assertRaises(ValueError):
            edit_model.llama_edit(LLAMA, "x", FILES, opener=Opener(HTTPError("u", 400, "e", {}, BytesIO(b""))))

    def test_a_redirect_is_never_followed(self):
        handler = edit_model._NoRedirect()
        with self.assertRaises(OSError):
            handler.redirect_request(None, None, 302, "Found", {}, "http://evil.example/")


class LlamaEditTests(EditCase):
    def setUp(self):
        super().setUp()
        self.catalog = {item["id"]: dict(item) for item in (LLAMA, CLOUD, OLLAMA)}
        self.mode.profiles = lambda identifier=None: list(self.catalog.values()) if identifier is None else self.catalog.get(identifier)
        self.mode._identity = lambda config: {"name": config["model"], "digest": "d1", "engine": config.get("provider", "ollama")}

    def llama_review(self, profile_id=LLAMA["id"]):
        return self.mode.prepare(
            "prepare_edit",
            {"session_id": self.session["id"], "paths": ["app.py"], "instruction": "trocar v1 por v2", "profile_id": profile_id},
        )

    def test_status_lists_only_local_llama_profiles(self):
        self.assertEqual(self.mode.status()["llama_profiles"], [{"id": LLAMA["id"], "name": "GGUF local", "model": "qwen2.5-coder-7b"}])

    def test_the_review_names_the_llama_server_and_sends_nothing(self):
        review = self.llama_review()
        preview = review["preview"]
        self.assertEqual((preview["engine"], preview["model"]), ("llama_cpp", "qwen2.5-coder-7b"))
        self.assertIn("llama.cpp", preview["effect"])
        self.assertIn("http://127.0.0.1:8080", preview["effect"])
        self.assertEqual(self.sent, [])

    def test_confirming_runs_the_llama_engine_and_stores_a_diff_only(self):
        review = self.llama_review()
        receipt = self.run_step("edit_generate", review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        sent = self.sent[0]
        self.assertEqual((sent["engine"], sent["config"]["provider"]), ("llama_cpp", "llama_cpp"))
        self.assertEqual(self.mode.status()["proposals"][0]["files"], ["app.py"])

    def test_cloud_unknown_missing_and_ollama_profiles_are_refused_before_any_send(self):
        for identifier in (CLOUD["id"], OLLAMA["id"], "d" * 32, 5, ["x"]):
            with self.assertRaises(DeveloperError, msg=str(identifier)):
                self.llama_review(identifier)
        self.mode.profiles = None
        with self.assertRaises(DeveloperError):
            self.llama_review()
        self.assertEqual(self.sent, [])
        with self.assertRaises(DeveloperError) as caught:
            self.mode.profiles = lambda identifier=None: CLOUD
            self.llama_review(CLOUD["id"])
        self.assertIn("nuvem", str(caught.exception))

    def test_a_profile_changed_or_removed_after_review_sends_nothing(self):
        review = self.llama_review()
        self.catalog[LLAMA["id"]] = {**LLAMA, "url": "http://127.0.0.1:9999"}
        receipt = self.run_step("edit_generate", review)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIs(receipt.evidence["execution_skipped"], True)
        self.assertEqual(self.sent, [])
        review = self.llama_review()
        del self.catalog[LLAMA["id"]]
        self.assertEqual(self.run_step("edit_generate", review).state, EffectState.FAILED)
        self.assertEqual(self.sent, [])

    def test_a_swapped_model_after_review_sends_nothing(self):
        review = self.llama_review()
        self.mode._identity = lambda config: {"name": config["model"], "digest": "OUTRO"}
        receipt = self.run_step("edit_generate", review)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertEqual(self.sent, [])

    def test_the_default_path_is_still_ollama(self):
        review = self.edit_review()
        self.assertEqual(review["preview"]["engine"], "ollama")
        self.assertEqual(self.run_step("edit_generate", review).state, EffectState.CONFIRMED)
        self.assertEqual(self.sent[0]["engine"], "ollama")


class RealWorkerTests(OfflineCase):
    """The real worker process against a fake llama.cpp server on loopback: nothing leaves this computer."""

    allow_loopback = True

    def setUp(self):
        super().setUp()
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

        outer = self
        self.seen = []
        self.reply = {"files": [{"path": "app.py", "content": "print('v2')\n"}]}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def respond(self, body):
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                outer.seen.append(("GET", self.path))
                self.respond({"data": [{"id": "fake.gguf"}]})

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                outer.seen.append(("POST", self.path, json.loads(self.rfile.read(length))))
                self.respond(completion(json.dumps(outer.reply)))

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)
        self.profile = {**LLAMA, "url": f"http://127.0.0.1:{self.server.server_address[1]}"}

    def run_worker(self, identity):
        import os
        import subprocess
        import sys
        from pathlib import Path

        import jarvis_core

        request = {
            "engine": "llama_cpp", "config": self.profile, "identity": identity, "instruction": "trocar v1 por v2",
            "files": [{"path": "app.py", "text": "print('v1')\n", "sha256": "x"}],
        }
        env = {**os.environ, "PYTHONPATH": str(Path(jarvis_core.__file__).resolve().parents[1])}
        done = subprocess.run(
            [sys.executable, "-m", "jarvis_core.developer_edit_worker"], input=json.dumps(request).encode(),
            capture_output=True, timeout=60, env=env,
        )
        return json.loads(done.stdout)

    def test_the_worker_checks_identity_asks_once_and_returns_the_proposal(self):
        output = self.run_worker("llama_cpp:fake.gguf")
        self.assertEqual(output["result"], self.reply)
        posts = [item for item in self.seen if item[0] == "POST"]
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0][1], "/v1/chat/completions")
        self.assertNotIn("tools", posts[0][2])
        self.assertEqual([item[0] for item in self.seen].count("GET"), 2, "identity checked before and after")

    def test_a_different_identity_stops_before_any_code_is_sent(self):
        output = self.run_worker("llama_cpp:outro.gguf")
        self.assertIn("error", output)
        self.assertEqual([item for item in self.seen if item[0] == "POST"], [])


class FakeProfiles:
    def __init__(self, *profiles):
        self.profiles = list(profiles)

    def snapshot(self):
        return {"version": 1, "default_id": "", "profiles": self.profiles, "project_id": "p"}

    project_id = "p"
    busy = False

    def close(self):
        pass

    def drain_audit(self, callback):
        pass

    def _expire(self):
        pass

    def summary(self, parameters):
        return ""

    def discard(self, identifier=None):
        pass


class LlamaAPITests(EditCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        from urllib.request import Request, urlopen

        from jarvis_core.backups import LocalBackupService
        from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
        from jarvis_core.local_api import LocalApiServer
        from jarvis_core.runtime import CoreRuntime
        from jarvis_core.storage import SQLiteRuntimeStore

        self.urlopen, self.Request = urlopen, Request
        self.mode._identity = lambda config: {"name": config["model"], "digest": "d1"}
        registry = CapabilityRegistry()
        registry.publish(CapabilityStatus("developer", CapabilityState.READY))
        runtime = CoreRuntime(registry, store=SQLiteRuntimeStore(self.root / "runtime2.sqlite3"))
        runtime.register_executor("developer", self.mode)
        self.catalog = FakeProfiles(LLAMA, CLOUD)
        self.server = LocalApiServer(
            runtime, registry, developer=self.mode, backups=LocalBackupService(self.root), ai_providers=self.catalog
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def call(self, path, payload=None):
        body = None if payload is None else json.dumps({**payload, "project_id": self.root.name}).encode()
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + self.server.token}
        try:
            with self.urlopen(self.Request(self.server.url + path, data=body, headers=headers), timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_status_lists_the_local_profiles_and_a_review_can_choose_one(self):
        code, status = self.call("/v1/developer")
        self.assertEqual([item["id"] for item in status["llama_profiles"]], [LLAMA["id"]])
        base = {"action": "prepare_edit", "session_id": self.session["id"], "paths": ["app.py"], "instruction": "trocar"}
        code, review = self.call("/v1/developer/preview", {**base, "profile_id": LLAMA["id"]})
        self.assertEqual((code, review["preview"]["engine"]), (200, "llama_cpp"), review)
        code, refused = self.call("/v1/developer/preview", {**base, "profile_id": CLOUD["id"]})
        self.assertEqual(code, 422)
        self.assertIn("nuvem", refused["message"])
        self.assertEqual(self.call("/v1/developer/preview", {**base, "profile_id": "e" * 32})[0], 422)
        self.assertEqual(self.sent, [], "reviews send nothing")
        self.catalog.profiles.clear()
        self.assertEqual(self.call("/v1/developer")[1]["llama_profiles"], [])
