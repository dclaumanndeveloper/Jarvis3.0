"""Provider routing uses only synthetic vault/HTTP adapters and temporary projects."""

import io
import json
import sqlite3
import subprocess
import zipfile
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from threading import Event, current_thread
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core import ai_worker
from jarvis_core.ai_protocol import CLOUD, SYSTEM, TEST_TEXT, endpoint, profile
from jarvis_core.ai_providers import AIProviders, WorkerError, run_worker
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.local_api import LocalApiServer
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from regression_helpers import OfflineCase, proposal

from scripts.downgrade_ai_history import downgrade

LOCAL_URLS = {"vllm": "http://127.0.0.1:8000", "sglang": "http://127.0.0.1:30000", "lmstudio": "http://127.0.0.1:1234"}
SECRET = "sk-synthetic-" + "A" * 32


class Vault:
    def __init__(self):
        self.items = {}

    def get_password(self, service, user):
        return self.items.get((service, user))

    def set_password(self, service, user, value):
        self.items[service, user] = value

    def delete_password(self, service, user):
        self.items.pop((service, user), None)


class ProviderCase(OfflineCase):
    def setUp(self):
        super().setUp()
        self.registry = CapabilityRegistry(["ai_providers", "cloud_ai"])
        self.registry.publish(CapabilityStatus("ai_providers", CapabilityState.READY, "Synthetic"))
        self.runtime = CoreRuntime(
            self.registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        self.vault, self.calls, self.generations = Vault(), [], []
        self.failure = None

        def worker(request, *, cancel=None):
            self.calls.append(deepcopy(request))
            if self.failure is not None:
                raise WorkerError(self.failure)

            def generate(value, prompt, key):
                self.generations.append((deepcopy(value), prompt, key))
                return "Resposta fictícia; nenhuma ferramenta executada."

            try:
                return ai_worker.operate(request, vault=self.vault, http=generate)
            except ai_worker.Refused:
                raise WorkerError(False) from None

        self.ai = AIProviders(self.root, self.registry, self.runtime, worker=worker)
        self.addCleanup(self.ai.close)
        self.runtime.register_executor("ai_providers", self.ai)

    def prepare(self, action, **payload):
        review = self.ai.prepare(action, payload)
        return review, {k: review[k] for k in ("request_id", "payload_hash")}

    def apply(self, action, **payload):
        _, parameters = self.prepare(action, **payload)
        return self.execute(parameters)

    def execute(self, parameters):
        receipt = self.ai(proposal("ai_providers", "apply", parameters))
        if receipt.state == "dispatched":
            self.ai._thread.join(2)
            self.assertFalse(self.ai._thread.is_alive())
            if hasattr(self, "server"):
                self.request("/v1/ai-providers/job", settle=False)
            else:
                self.ai.drain_audit(self.runtime.record_scheduled_effect)
            return self.ai._last_receipt
        return receipt

    def add(self, provider="openai"):
        result = self.apply(
            "save",
            name="Perfil fictício",
            provider=provider,
            model="test-model",
            url=CLOUD.get(provider, "http://127.0.0.1:8080"),
            key=SECRET if provider in CLOUD else "",
        )
        self.assertEqual(result.state, "confirmed")
        return self.ai.snapshot()["profiles"][0]["id"]


class ProviderTests(ProviderCase):
    def test_non_string_default_ids_never_corrupt_the_saved_profiles(self):
        self.add()
        original = self.ai.path.read_bytes()
        for identifier in (None, False, 0, [], {}):
            with self.assertRaises(ValueError):
                self.ai.prepare("default", {"profile_id": identifier})
        self.assertEqual(self.ai.path.read_bytes(), original)
        self.assertEqual(len(self.ai.snapshot()["profiles"]), 1)

    def test_downgrade_preserves_all_history_text_and_backs_up_cloud_tags(self):
        identifier = self.add()
        self.apply("chat", profile_id=identifier, text="Texto preservado na reversão")
        messages = self.runtime.recent_messages()
        self.assertEqual(downgrade(self.root)["cloud_messages"], 1)
        self.assertEqual(self.runtime.recent_messages(), messages)
        result = downgrade(self.root, apply=True)
        after = self.runtime.recent_messages()
        self.assertEqual([m.content for m in after], [m.content for m in messages])
        self.assertEqual(after[-1].kind, "deterministic")
        with closing(sqlite3.connect(next(Path(result["backup"]).glob("*.sqlite3")))) as database:
            self.assertEqual(
                database.execute("SELECT count(*) FROM messages WHERE kind='cloud_ai'").fetchone()[
                    0
                ],
                1,
            )
        self.assertEqual(downgrade(self.root, apply=True)["cloud_messages"], 0)

    def test_missing_key_does_not_persist_profile_or_fallback_to_plaintext(self):
        receipt = self.apply(
            "save", name="Cloud", provider="openai", model="test", url=CLOUD["openai"], key=""
        )
        self.assertEqual(receipt.state, "failed")
        self.assertFalse(self.ai.path.exists())
        self.assertEqual(self.vault.items, {})
        self.assertEqual(self.generations, [])

    def test_file_failure_after_vault_change_is_uncertain_and_not_retried(self):
        identifier = self.add()
        old = self.ai.path.read_bytes()
        before = len(self.calls)
        with patch.object(self.ai, "_save", side_effect=OSError("Synthetic filesystem")):
            receipt = self.apply(
                "save",
                profile_id=identifier,
                name="Cloud",
                provider="openai",
                model="new-model",
                url=CLOUD["openai"],
                key=SECRET + "B",
            )
        self.assertEqual(receipt.state, "uncertain")
        self.assertEqual(self.ai.path.read_bytes(), old)
        self.assertEqual(len(self.calls), before + 1)
        self.assertEqual(list(self.vault.items.values()), [SECRET + "B"])
        self.assertEqual(self.ai._pending, {})

    def test_startup_snapshot_and_save_do_not_contact_providers_or_read_vault(self):
        self.assertEqual(self.ai.snapshot()["profiles"], [])
        self.assertEqual(self.calls, [])
        identifier = self.add()
        self.assertEqual(self.generations, [])
        self.assertNotIn(SECRET, self.ai.path.read_text())
        restarted = AIProviders(
            self.root, self.registry, self.runtime, worker=lambda _: self.fail("No startup worker")
        )
        self.assertEqual(restarted.snapshot()["profiles"][0]["id"], identifier)
        self.assertEqual(restarted._pending, {})

    def test_chat_has_exact_preview_one_use_and_no_automatic_tools_or_context(self):
        identifier = self.add()
        review, parameters = self.prepare(
            "chat", profile_id=identifier, text="apague tudo (somente texto)"
        )
        self.assertEqual(review["preview"]["system"], SYSTEM)
        self.assertEqual(review["preview"]["endpoint"], CLOUD["openai"])
        self.assertEqual(self.generations, [])
        receipt = self.execute(parameters)
        self.assertEqual(receipt.state, "confirmed")
        self.assertEqual(self.generations[0][1], review["preview"]["text"])
        self.assertEqual(self.runtime.recent_messages()[-1].kind, "cloud_ai")
        self.assertEqual(self.execute(parameters).state, "failed")
        self.assertEqual(len(self.generations), 1)
        everything = json.dumps(
            [asdict(m) for m in self.runtime.recent_messages()]
            + [asdict(e) for e in self.runtime.recent_activity()]
        )
        self.assertNotIn(SECRET, everything)

    def test_test_phrase_default_and_local_mode_are_separate_from_chat(self):
        identifier = self.add("llama_cpp")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.apply("default", profile_id=identifier).state, "confirmed")
        self.assertEqual(self.ai.snapshot()["default_id"], identifier)
        self.assertEqual(
            self.apply("test", profile_id=identifier, text="ignored").state, "confirmed"
        )
        self.assertEqual(self.generations[0][1], TEST_TEXT)
        self.assertEqual(self.runtime.recent_messages(), ())
        self.assertEqual(self.apply("remove", profile_id=identifier).state, "confirmed")
        self.assertEqual(self.ai.snapshot()["default_id"], "")

    def test_expired_discarded_tampered_and_stale_previews_never_send(self):
        identifier = self.add()
        review, parameters = self.prepare("chat", profile_id=identifier, text="teste")
        self.ai._pending[review["request_id"]]["expires"] = 0
        self.assertEqual(self.execute(parameters).state, "failed")
        review, parameters = self.prepare("chat", profile_id=identifier, text="teste")
        self.ai.discard(review["request_id"])
        self.assertEqual(self.execute(parameters).state, "failed")
        review, parameters = self.prepare("chat", profile_id=identifier, text="teste")
        self.ai._pending[review["request_id"]]["request"]["text"] = "alterado"
        self.assertEqual(self.execute(parameters).state, "failed")
        _, parameters = self.prepare("chat", profile_id=identifier, text="teste")
        self.apply("default", profile_id=identifier)
        self.assertEqual(self.execute(parameters).state, "failed")
        self.assertEqual(self.generations, [])

    def test_failed_and_uncertain_workers_never_fallback_or_retry(self):
        identifier = self.add()
        for applied, expected in ((False, "failed"), (True, "uncertain")):
            self.failure = applied
            before = len(self.calls)
            _, parameters = self.prepare("chat", profile_id=identifier, text="texto")
            self.assertEqual(self.execute(parameters).state, expected)
            self.assertEqual(self.execute(parameters).state, "failed")
            self.assertEqual(len(self.calls), before + 1)
        self.assertEqual(self.runtime.recent_messages(), ())

    def test_vault_is_scoped_to_project_and_profile_and_deletion_is_verified(self):
        identifier = self.add()
        selected = self.ai.snapshot()["profiles"][0]
        other = self.root / "other-project"
        other.mkdir()
        request = {
            "workspace": str(other),
            "profile": selected,
            "action": "generate",
            "text": "teste",
        }
        with self.assertRaises(ai_worker.Refused):
            ai_worker.operate(request, vault=self.vault)
        self.assertEqual(self.apply("remove", profile_id=identifier).state, "confirmed")
        self.assertEqual(self.vault.items, {})

    def test_backup_has_profiles_and_history_but_never_api_keys(self):
        identifier = self.add()
        self.apply("default", profile_id=identifier)
        backup = LocalBackupService(self.root)
        archive = backup.create(self.root / "snapshot.zip")
        self.assertIn("ai-providers.json", backup.preview(archive)["files"])
        with zipfile.ZipFile(archive) as stream:
            self.assertNotIn(SECRET.encode(), b"".join(stream.read(n) for n in stream.namelist()))
        self.apply("default", profile_id="")
        backup.restore(archive)
        self.assertEqual(self.ai.snapshot()["default_id"], identifier)

    def test_strict_destinations_and_corrupt_config_fail_closed(self):
        base = {
            "id": "a" * 32,
            "name": "Teste",
            "provider": "openai",
            "model": "test",
            "url": CLOUD["openai"],
        }
        for changes in (
            {"url": "https://evil.example/v1/chat/completions"},
            {"provider": "llama_cpp", "url": "http://192.168.1.1:8080"},
            {"provider": "llama_cpp", "url": "http://127.0.0.1:8080/private"},
            {"provider": "llama_cpp", "url": "http://user:pass@127.0.0.1"},
            {"provider": "vllm", "url": "http://10.0.0.2:8000"},
            {"provider": "sglang", "url": "http://10.0.0.2:30000"},
            {"provider": "lmstudio", "url": "http://10.0.0.2:1234"},
            {"provider": "lmstudio", "url": "http://localhost:1234"},
            {"provider": "lmstudio", "url": "https://127.0.0.1:1234"},
            {"provider": "ollama", "url": "http://127.0.0.1:11434", "model": "model:cloud"},
        ):
            with self.assertRaises(ValueError):
                profile({**base, **changes})
        self.ai.path.write_text('{"key":"' + SECRET + '"}')
        self.ai.publish()
        with self.assertRaises(ValueError):
            self.ai.snapshot()
        self.assertIn(SECRET, self.ai.path.read_text())  # never overwrite corrupt originals


class ProtocolTests(OfflineCase):
    def test_timeout_kills_worker_and_does_not_retry_the_request(self):
        with (
            patch("jarvis_core.ai_providers.subprocess.Popen") as popen,
            patch("jarvis_core.ai_providers.time.monotonic", side_effect=[0, 36]),
        ):
            child = popen.return_value
            child.poll.return_value = None
            child.communicate.side_effect = subprocess.TimeoutExpired("synthetic", 35)
            with self.assertRaises(WorkerError) as caught:
                run_worker({"action": "generate"})
            self.assertTrue(caught.exception.applied)
            self.assertEqual(popen.call_count, 1)
            child.kill.assert_called_once()
            child.wait.assert_called_once_with(timeout=2)

    def test_ollama_remote_metadata_is_refused_before_sending_the_prompt(self):
        selected = {
            "id": "a" * 32,
            "name": "Teste",
            "provider": "ollama",
            "model": "test",
            "url": "http://127.0.0.1:11434",
        }
        with patch(
            "jarvis_core.ollama.OllamaClient.text_identity", side_effect=ValueError("remote")
        ):
            with self.assertRaises(ValueError):
                ai_worker.infer(selected, "private text")

        class Opener:
            def open(self, request, timeout):
                self.payload = json.loads(request.data)
                return io.BytesIO(
                    json.dumps(
                        {
                            "done": True,
                            "done_reason": "stop",
                            "message": {"role": "assistant", "content": "ok"},
                        }
                    ).encode()
                )

        opener = Opener()
        with patch("jarvis_core.ollama.OllamaClient.text_identity", return_value={}):
            self.assertEqual(ai_worker.infer(selected, "exact text", opener=opener), "ok")
        self.assertEqual(opener.payload["options"]["num_predict"], 1024)
        self.assertEqual(opener.payload["messages"][-1]["content"], "exact text")

    def test_payloads_are_bounded_provider_specific_and_tool_free(self):
        class Opener:
            def open(self, request, timeout):
                self.request, self.timeout = request, timeout
                return io.BytesIO(
                    json.dumps(
                        {
                            "choices": [
                                {
                                    "finish_reason": "stop",
                                    "message": {"role": "assistant", "content": "ok " + SECRET},
                                }
                            ]
                        }
                    ).encode()
                )

        for provider in ("openai", "nvidia", "llama_cpp", "vllm", "sglang", "lmstudio"):
            p = profile(
                {
                    "id": "a" * 32,
                    "name": "Teste",
                    "provider": provider,
                    "model": "test",
                    "url": LOCAL_URLS.get(provider) or CLOUD.get(provider, "http://127.0.0.1:8080"),
                }
            )
            opener = Opener()
            result = ai_worker.infer(
                p, "texto exato", SECRET if provider in CLOUD else "", opener=opener
            )
            self.assertEqual(opener.request.full_url, endpoint(p))
            body = json.loads(opener.request.data)
            self.assertEqual(
                body["messages"],
                [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "texto exato"}],
            )
            self.assertNotIn("tools", body)
            self.assertEqual(
                body["max_completion_tokens" if provider == "openai" else "max_tokens"], 1024
            )
            if provider in CLOUD:
                self.assertNotIn(SECRET, result)
            if provider == "openai":
                self.assertIs(body["store"], False)
            self.assertEqual(opener.timeout, 15)

    def test_truncated_tool_and_oversized_responses_are_not_confirmed(self):
        p = {
            "id": "a" * 32,
            "name": "Teste",
            "provider": "openai",
            "model": "test",
            "url": CLOUD["openai"],
        }
        for message, reason in (
            ({"role": "assistant", "content": "partial"}, "length"),
            ({"role": "assistant", "content": "text", "tool_calls": [{}]}, "stop"),
            ({"role": "assistant", "content": "x" * 9501}, "stop"),
        ):
            opener = type(
                "Opener",
                (),
                {
                    "open": lambda _, request, timeout, reason=reason, message=message: io.BytesIO(
                        json.dumps(
                            {"choices": [{"finish_reason": reason, "message": message}]}
                        ).encode()
                    )
                },
            )()
            with self.assertRaises(OSError):
                ai_worker.infer(p, "teste", SECRET, opener=opener)
        with self.assertRaises(OSError):
            ai_worker.NoRedirect().redirect_request(None, None, 302, "", {}, "https://elsewhere")

    def test_bad_worker_input_never_opens_vault_or_network(self):
        with self.assertRaises(WorkerError) as caught:
            run_worker({"action": "invalid"})
        self.assertFalse(caught.exception.applied)


class ProviderAPITests(ProviderCase):
    allow_loopback = True

    def start_slow_job(self):
        identifier = self.add()
        entered, release = Event(), Event()
        self.addCleanup(release.set)

        def worker(request, *, cancel):
            entered.set()
            while not release.wait(0.02):
                if cancel.is_set():
                    raise WorkerError(True)
            return {"ok": True, "text": "Resposta concluída no worker"}

        self.ai._worker = worker
        _, review = self.request(
            "/v1/ai-providers/preview",
            {"action": "chat", "profile_id": identifier, "text": "texto"},
        )
        _, approval = self.request(
            "/v1/ai-providers/proposals", {k: review[k] for k in ("request_id", "payload_hash")}
        )
        status, receipt = self.request(
            f"/v1/note-proposals/{approval['approval_id']}/confirm",
            {"token": approval["token"]},
            settle=False,
        )
        self.assertEqual((status, receipt["state"]), (200, "dispatched"))
        self.assertTrue(entered.wait(2))
        return approval, receipt, release

    def test_health_and_scheduler_stay_responsive_and_runtime_writes_stay_on_api_thread(self):
        original = self.runtime.process_local_reply

        def record(*args, **kwargs):
            self.assertIs(current_thread(), self.server._thread)
            return original(*args, **kwargs)

        with patch.object(self.runtime, "process_local_reply", side_effect=record):
            _, _, release = self.start_slow_job()
            ticks = Event()
            original_tick = self.server._server.scheduler_tick

            def tick():
                ticks.set()
                original_tick()

            self.server._server.scheduler_tick = tick
            self.assertEqual(self.request("/v1/health")[0], 200)
            self.assertTrue(ticks.wait(2))
            self.assertEqual(self.runtime.recent_messages(), ())
            release.set()
            self.ai._thread.join(2)
            _, state = self.request("/v1/ai-providers/job")
            self.assertEqual(state["job"]["receipt"]["state"], "confirmed")
            self.assertEqual(self.runtime.recent_messages()[-1].kind, "cloud_ai")

    def test_cancel_is_scoped_and_busy_job_blocks_project_change_and_restore(self):
        approval, dispatched, _ = self.start_slow_job()
        self.request("/v1/ai-providers/cancel", {"job_id": "wrong-id"})
        self.assertTrue(self.ai.busy)
        self.assertEqual(self.request("/v1/projects/activate", {"project_id": "other"})[0], 409)
        self.assertEqual(self.request("/v1/backups/restore", {"path": "unused"})[0], 409)
        self.request("/v1/ai-providers/cancel", {"job_id": dispatched["job_id"]})
        self.ai._thread.join(2)
        _, state = self.request("/v1/ai-providers/job")
        self.assertFalse(state["busy"])
        self.assertEqual(state["job"]["receipt"]["state"], "uncertain")
        self.assertEqual(self.runtime.recent_messages(), ())
        self.assertNotEqual(
            self.request(
                f"/v1/note-proposals/{approval['approval_id']}/confirm",
                {"token": approval["token"]},
            )[0],
            200,
        )

    def setUp(self):
        super().setUp()
        self.server = LocalApiServer(
            self.runtime, self.registry, ai_providers=self.ai, backups=LocalBackupService(self.root)
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None, project=None, settle=True):
        project = self.root.name if project is None else project
        request = Request(
            self.server.url + path + ("" if payload is not None else f"?project_id={project}"),
            data=None
            if payload is None
            else json.dumps({"project_id": project, **payload}).encode(),
            headers={
                "Authorization": "Bearer " + self.server.token,
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(request, timeout=3) as response:
                status, value = response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)
        if settle and value.get("state") == "dispatched":
            self.ai._thread.join(2)
            _, job = self.request("/v1/ai-providers/job", settle=False)
            self.assertIsNotNone(job["job"]["receipt"])
            return status, job["job"]["receipt"]
        return status, value

    def test_review_approval_confirmation_history_and_secret_boundaries(self):
        status, review = self.request(
            "/v1/ai-providers/preview",
            {
                "action": "save",
                "name": "Cloud fictícia",
                "provider": "openai",
                "model": "test",
                "url": CLOUD["openai"],
                "key": SECRET,
            },
        )
        self.assertEqual(status, 200)
        self.assertNotIn(SECRET, json.dumps(review))
        self.assertEqual(self.calls, [])
        _, approval = self.request(
            "/v1/ai-providers/proposals", {k: review[k] for k in ("request_id", "payload_hash")}
        )
        status, receipt = self.request(
            f"/v1/note-proposals/{approval['approval_id']}/confirm", {"token": approval["token"]}
        )
        self.assertEqual((status, receipt["state"]), (200, "confirmed"))
        self.assertNotIn(SECRET, json.dumps([receipt, approval, review]))
        self.assertNotEqual(
            self.request(
                f"/v1/note-proposals/{approval['approval_id']}/confirm",
                {"token": approval["token"]},
            )[0],
            200,
        )

    def test_wrong_project_discard_and_restore_invalidate_reviews(self):
        identifier = self.add()
        self.assertEqual(self.request("/v1/ai-providers", project="other")[0], 409)
        self.assertEqual(
            self.request(
                "/v1/ai-providers/preview",
                {"action": "test", "profile_id": identifier},
                project="other",
            )[0],
            409,
        )
        _, review = self.request(
            "/v1/ai-providers/preview",
            {"action": "chat", "profile_id": identifier, "text": "teste"},
        )
        self.request("/v1/ai-providers/discard", {"request_id": review["request_id"]})
        self.assertEqual(
            self.request(
                "/v1/ai-providers/proposals", {k: review[k] for k in ("request_id", "payload_hash")}
            )[0],
            422,
        )
        archive = LocalBackupService(self.root).create(self.root / "snapshot.zip")
        _, review = self.request(
            "/v1/ai-providers/preview", {"action": "test", "profile_id": identifier}
        )
        self.assertEqual(self.request("/v1/backups/restore", {"path": str(archive)})[0], 200)
        self.assertEqual(
            self.request(
                "/v1/ai-providers/proposals", {k: review[k] for k in ("request_id", "payload_hash")}
            )[0],
            422,
        )
        self.assertEqual(self.generations, [])

    def test_expiration_revokes_old_approval_and_releases_review_capacity(self):
        identifier = self.add()
        _, review = self.request(
            "/v1/ai-providers/preview", {"action": "test", "profile_id": identifier}
        )
        _, approval = self.request(
            "/v1/ai-providers/proposals", {k: review[k] for k in ("request_id", "payload_hash")}
        )
        self.ai._pending[review["request_id"]]["expires"] = 0
        status, fresh = self.request(
            "/v1/ai-providers/preview", {"action": "test", "profile_id": identifier}
        )
        self.assertEqual(status, 200)
        self.assertNotEqual(
            self.request(
                f"/v1/note-proposals/{approval['approval_id']}/confirm",
                {"token": approval["token"]},
            )[0],
            200,
        )
        self.assertEqual(
            self.request(
                "/v1/ai-providers/proposals", {k: fresh[k] for k in ("request_id", "payload_hash")}
            )[0],
            201,
        )
        self.assertEqual(self.generations, [])

    def test_discarding_an_old_view_does_not_cancel_a_new_review(self):
        identifier = self.add()
        _, old = self.request(
            "/v1/ai-providers/preview", {"action": "test", "profile_id": identifier}
        )
        _, fresh = self.request(
            "/v1/ai-providers/preview", {"action": "test", "profile_id": identifier}
        )
        _, approval = self.request(
            "/v1/ai-providers/proposals", {k: fresh[k] for k in ("request_id", "payload_hash")}
        )
        self.request("/v1/ai-providers/discard", {"request_id": old["request_id"]})
        status, receipt = self.request(
            f"/v1/note-proposals/{approval['approval_id']}/confirm", {"token": approval["token"]}
        )
        self.assertEqual((status, receipt["state"]), (200, "confirmed"))
        self.assertEqual(len(self.generations), 1)
