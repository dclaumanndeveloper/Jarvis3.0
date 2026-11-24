import hashlib
import json
import os
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import jarvis_core
from jarvis_core import ai_worker, edit_model, meeting_worker
from jarvis_core.ai_providers import AIProviders
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.local_api import LocalApiServer
from jarvis_core.meetings import Meetings
from jarvis_core.projects import ProjectCatalog
from jarvis_core.receipts import EffectState
from jarvis_core.runtime import CoreRuntime
from jarvis_core.turns import ActionProposal
from regression_helpers import OfflineCase
from test_developer_llama import CLOUD, LLAMA, OLLAMA, Opener, completion
from test_research_cloud import NVIDIA, SECRET, FakeVault
from test_research_llama import Profiles


class MeetingWorkerTests(OfflineCase):
    def test_openai_and_nvidia_worker_succeed_and_scrub_key_without_tools_or_retry(self):
        workspace = str(self.root / "proj")
        Path(workspace).mkdir()
        vault = FakeVault(
            {
                (ai_worker.service(workspace, CLOUD), "api-key"): SECRET,
                (ai_worker.service(workspace, NVIDIA), "api-key"): SECRET,
            }
        )
        opener = Opener(completion(f"Ata ok com {SECRET}"))
        out = meeting_worker.execute_request(
            {
                "config": CLOUD,
                "workspace": workspace,
                "system": "Sistema",
                "user": "Trecho da reunião",
                "json_mode": False,
                "max_tokens": 2048,
            },
            vault=vault,
            cloud_http=lambda p, s, u, k, **kw: edit_model.cloud_complete(
                p, s, u, k, opener=opener, **kw
            ),
        )
        self.assertTrue(out["sent"])
        self.assertEqual(out["result"], "Ata ok com [chave removida]")
        self.assertEqual(len(opener.requests), 1)
        sent = json.loads(opener.requests[0][0].data)
        self.assertEqual(sent["store"], False)
        self.assertEqual(sent["max_completion_tokens"], 2048)
        self.assertNotIn("tools", sent)
        self.assertNotIn("response_format", sent)

        nv_json = json.dumps({"items": []})
        nv_opener = Opener(completion(nv_json))
        out_nv = meeting_worker.execute_request(
            {
                "config": NVIDIA,
                "workspace": workspace,
                "system": "Sistema",
                "user": "Trecho",
                "json_mode": True,
                "max_tokens": 2048,
            },
            vault=vault,
            cloud_http=lambda p, s, u, k, **kw: edit_model.cloud_complete(
                p, s, u, k, opener=nv_opener, **kw
            ),
        )
        self.assertEqual(out_nv, {"result": nv_json, "sent": True})
        nv_sent = json.loads(nv_opener.requests[0][0].data)
        self.assertEqual(nv_sent["max_tokens"], 2048)
        self.assertEqual(nv_sent["response_format"], {"type": "json_object"})

    def test_worker_pre_send_and_post_send_error_classification(self):
        workspace = str(self.root / "proj")
        Path(workspace).mkdir()
        vault = FakeVault({(ai_worker.service(workspace, CLOUD), "api-key"): SECRET})

        bad_key = meeting_worker.execute_request(
            {
                "config": CLOUD,
                "workspace": workspace,
                "system": "Sys",
                "user": "User",
                "json_mode": False,
                "max_tokens": 2048,
            },
            vault=FakeVault({}),
        )
        self.assertEqual(
            (bad_key["sent"], bad_key["applied"], bad_key["pre_send"]),
            (False, False, True),
        )

        refused = meeting_worker.execute_request(
            {
                "config": CLOUD,
                "workspace": workspace,
                "system": "Sys",
                "user": "User",
                "json_mode": False,
                "max_tokens": 2048,
            },
            vault=vault,
            cloud_http=lambda p, s, u, k, **kw: edit_model.cloud_complete(
                p,
                s,
                u,
                k,
                opener=Opener(HTTPError("u", 401, "unauthorized", {}, BytesIO(b""))),
                **kw,
            ),
        )
        self.assertEqual(
            (refused["sent"], refused["applied"], refused["pre_send"]),
            (True, False, False),
        )

        bad_json = meeting_worker.execute_request(
            {
                "config": CLOUD,
                "workspace": workspace,
                "system": "Sys",
                "user": "User",
                "json_mode": True,
                "max_tokens": 2048,
            },
            vault=vault,
            cloud_http=lambda p, s, u, k, **kw: edit_model.cloud_complete(
                p, s, u, k, opener=Opener(completion("nao-json")), **kw
            ),
        )
        self.assertEqual(
            (bad_json["sent"], bad_json["applied"], bad_json["pre_send"]),
            (True, True, False),
        )

        timeout_err = meeting_worker.execute_request(
            {
                "config": CLOUD,
                "workspace": workspace,
                "system": "Sys",
                "user": "User",
                "json_mode": False,
                "max_tokens": 2048,
            },
            vault=vault,
            cloud_http=lambda p, s, u, k, **kw: edit_model.cloud_complete(
                p, s, u, k, opener=Opener(TimeoutError("rede")), **kw
            ),
        )
        self.assertEqual(
            (timeout_err["sent"], timeout_err["applied"], timeout_err["pre_send"]),
            (True, True, False),
        )

    def test_real_subprocess_worker_refuses_invalid_workspace(self):
        env = {
            k: v
            for k, v in os.environ.items()
            if k in {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "PYTHONHOME"}
        }
        env["PYTHONPATH"] = str(Path(jarvis_core.__file__).resolve().parents[1])
        proc = subprocess.run(
            [sys.executable, "-m", "jarvis_core.meeting_worker"],
            input=json.dumps(
                {
                    "config": CLOUD,
                    "workspace": "relative/not-absolute",
                    "system": "Sys",
                    "user": "Trecho",
                    "json_mode": False,
                    "max_tokens": 2048,
                }
            ).encode(),
            capture_output=True,
            timeout=15,
            env=env,
        )
        self.assertEqual(proc.returncode, 0)
        out = json.loads(proc.stdout)
        self.assertEqual((out["sent"], out["applied"], out["pre_send"]), (False, False, True))


class MeetingProfileServiceTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.profiles = Profiles(OLLAMA, LLAMA, CLOUD, NVIDIA)
        self.ai = SimpleNamespace(
            value={"enabled": False, "url": "http://127.0.0.1:11434", "model": "base"}
        )
        self.workspace = str(self.root)
        self.meetings = Meetings(
            self.root / "meetings",
            self.ai,
            profiles=self.profiles,
            ai_workspace=lambda: self.workspace,
        )
        self.transcript = (
            "Ana deve revisar contratos até 2026-11-25. "
            "Decidimos publicar versão interna. Falta aprovar escopo."
        )
        save = ActionProposal(
            "meetings",
            "save",
            {"title": "Alinhamento", "transcript": self.transcript},
            "Salvar",
        )
        self.assertEqual(self.meetings(save).state, EffectState.CONFIRMED)
        self.meeting_id = save.id

    def test_ollama_profile_uses_selected_profile_even_when_default_disabled(self):
        seen = []

        def fake_generate(client_self, prompt, *, context="", json_mode=False):
            seen.append((client_self._url, client_self._model, json_mode))
            if json_mode:
                return json.dumps(
                    {
                        "items": [
                            {
                                "kind": "task",
                                "text": "Revisar contratos",
                                "assignee": "Ana",
                                "due_date": "2026-11-25",
                                "evidence": "Ana deve revisar contratos até 2026-11-25.",
                            }
                        ]
                    }
                )
            return "Ata gerada pelo perfil Ollama"

        _, draft_params = self.meetings.prepare_proposal(
            "draft", {"meeting_id": self.meeting_id, "profile_id": OLLAMA["id"]}
        )
        _, suggest_params = self.meetings.prepare_proposal(
            "suggest", {"meeting_id": self.meeting_id, "profile_id": OLLAMA["id"]}
        )
        with patch("jarvis_core.meetings.OllamaClient.generate", new=fake_generate):
            self.assertEqual(
                self.meetings(ActionProposal("meetings", "draft", draft_params, "Ata")).state,
                EffectState.CONFIRMED,
            )
            self.assertEqual(
                self.meetings(
                    ActionProposal("meetings", "suggest", suggest_params, "Sugestões")
                ).state,
                EffectState.CONFIRMED,
            )
        self.assertEqual(
            seen,
            [
                (OLLAMA["url"], OLLAMA["model"], False),
                (OLLAMA["url"], OLLAMA["model"], True),
            ],
        )
        self.assertEqual(
            self.meetings.get(self.meeting_id)["draft"], "Ata gerada pelo perfil Ollama"
        )
        self.assertEqual(len(self.meetings.get(self.meeting_id)["suggestions"]), 1)

    def test_llama_cpp_draft_and_suggest_work_and_fail_without_fallback(self):
        self.ai.value["enabled"] = True
        opener = Opener(
            completion("Ata via llama.cpp"),
            completion(
                json.dumps(
                    {
                        "items": [
                            {
                                "kind": "decision",
                                "text": "Publicar versão interna",
                                "assignee": "",
                                "due_date": "",
                                "evidence": "Decidimos publicar versão interna.",
                            }
                        ]
                    }
                )
            ),
        )
        _, draft_params = self.meetings.prepare_proposal(
            "draft", {"meeting_id": self.meeting_id, "profile_id": LLAMA["id"]}
        )
        _, suggest_params = self.meetings.prepare_proposal(
            "suggest", {"meeting_id": self.meeting_id, "profile_id": LLAMA["id"]}
        )
        real_llama = edit_model.llama_complete
        with (
            patch("jarvis_core.meetings.OllamaClient.generate") as ollama_gen,
            patch(
                "jarvis_core.edit_model.llama_complete",
                side_effect=lambda *a, **kw: real_llama(*a, opener=opener, **kw),
            ),
        ):
            self.assertEqual(
                self.meetings(ActionProposal("meetings", "draft", draft_params, "Ata")).state,
                EffectState.CONFIRMED,
            )
            self.assertEqual(
                self.meetings(
                    ActionProposal("meetings", "suggest", suggest_params, "Sugestões")
                ).state,
                EffectState.CONFIRMED,
            )
        ollama_gen.assert_not_called()
        self.assertEqual(self.meetings.get(self.meeting_id)["draft"], "Ata via llama.cpp")
        self.assertEqual(self.meetings.get(self.meeting_id)["suggestions"][0]["kind"], "decision")

        fail_opener = Opener(HTTPError("u", 500, "err", {}, BytesIO(b"")))
        _, draft2 = self.meetings.prepare_proposal(
            "draft", {"meeting_id": self.meeting_id, "profile_id": LLAMA["id"]}
        )
        with (
            patch("jarvis_core.meetings.OllamaClient.generate") as ollama_gen,
            patch(
                "jarvis_core.edit_model.llama_complete",
                side_effect=lambda *a, **kw: real_llama(*a, opener=fail_opener, **kw),
            ),
        ):
            receipt = self.meetings(ActionProposal("meetings", "draft", draft2, "Ata"))
        ollama_gen.assert_not_called()
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertTrue(receipt.evidence.get("execution_skipped"))
        self.assertIn("llama.cpp", receipt.message)

    def test_cloud_draft_multi_chunk_resume_and_profile_switch_invalidation(self):
        long_text = "A" * 6000 + "B" * 6000 + "Final"
        save = ActionProposal(
            "meetings", "save", {"title": "Longa", "transcript": long_text}, "Salvar"
        )
        self.meetings(save)
        long_id = save.id
        calls = []
        fail_once = [True]

        def worker(req):
            calls.append((req["config"]["id"], req["user"][-8:]))
            if fail_once[0] and len(calls) == 2:
                fail_once[0] = False
                return {"error": "Timeout cloud", "sent": True, "applied": True, "pre_send": False}
            return {"result": f"Resumo-{req['config']['provider']}-{len(calls)}", "sent": True}

        self.meetings.cloud_worker = worker
        self.ai.value["enabled"] = True
        summary, params = self.meetings.prepare_proposal(
            "draft", {"meeting_id": long_id, "profile_id": CLOUD["id"]}
        )
        self.assertIn("ATENÇÃO — ENVIO PARA FORA DO COMPUTADOR", summary)
        self.assertIn("3 trecho(s)", summary)
        self.assertIn(CLOUD["url"], summary)

        with patch("jarvis_core.meetings.OllamaClient.generate") as ollama_gen:
            first = self.meetings(ActionProposal("meetings", "draft", params, summary))
            self.assertEqual(first.state, EffectState.UNCERTAIN)
            self.assertEqual(first.evidence, {})
            self.assertIn("sem fallback local", first.message)
            # Chunk 1 succeeded, chunk 2 failed => resume skips chunk 1 for OpenAI.
            calls.clear()
            _, params_retry = self.meetings.prepare_proposal(
                "draft", {"meeting_id": long_id, "profile_id": CLOUD["id"]}
            )
            resumed = self.meetings(ActionProposal("meetings", "draft", params_retry, summary))
            self.assertEqual(resumed.state, EffectState.CONFIRMED)
            # Only chunk 2, chunk 3, and consolidation ran (3 calls, chunk 1 skipped).
            self.assertEqual(len(calls), 3)

            # Switching to NVIDIA invalidates OpenAI's .draft-progress signature.
            calls.clear()
            _, nv_params = self.meetings.prepare_proposal(
                "draft", {"meeting_id": long_id, "profile_id": NVIDIA["id"]}
            )
            nv_receipt = self.meetings(ActionProposal("meetings", "draft", nv_params, summary))
            self.assertEqual(nv_receipt.state, EffectState.CONFIRMED)
            self.assertEqual(len(calls), 4)
        ollama_gen.assert_not_called()

    def test_cloud_suggest_error_classification_and_literal_quote_validation(self):
        long_item = self.meetings.get(self.meeting_id)
        before_bytes = (self.meetings.directory / f"{self.meeting_id}.json").read_bytes()

        # Pre-send failure => FAILED with execution_skipped=True.
        self.meetings.cloud_worker = lambda req: {
            "error": "Chave ausente no cofre.",
            "sent": False,
            "applied": False,
            "pre_send": True,
        }
        _, p1 = self.meetings.prepare_proposal(
            "suggest", {"meeting_id": self.meeting_id, "profile_id": CLOUD["id"]}
        )
        r1 = self.meetings(ActionProposal("meetings", "suggest", p1, "s"))
        self.assertEqual(r1.state, EffectState.FAILED)
        self.assertTrue(r1.evidence.get("execution_skipped"))

        # HTTP 401 on chunk 1 => FAILED without execution_skipped.
        self.meetings.cloud_worker = lambda req: {
            "error": "Provedor recusou 401.",
            "sent": True,
            "applied": False,
            "pre_send": False,
        }
        r2 = self.meetings(ActionProposal("meetings", "suggest", p1, "s"))
        self.assertEqual(r2.state, EffectState.FAILED)
        self.assertEqual(r2.evidence, {})

        # Hallucinated quote returned by cloud => UNCERTAIN and meeting unchanged.
        self.meetings.cloud_worker = lambda req: {
            "result": json.dumps(
                {
                    "items": [
                        {
                            "kind": "task",
                            "text": "Algo",
                            "assignee": "",
                            "due_date": "",
                            "evidence": "Citação inventada",
                        }
                    ]
                }
            ),
            "sent": True,
        }
        r3 = self.meetings(ActionProposal("meetings", "suggest", p1, "s"))
        self.assertEqual(r3.state, EffectState.UNCERTAIN)
        self.assertEqual(r3.evidence, {})
        self.assertEqual(
            (self.meetings.directory / f"{long_item['id']}.json").read_bytes(), before_bytes
        )

        # Valid literal quote => CONFIRMED.
        self.meetings.cloud_worker = lambda req: {
            "result": json.dumps(
                {
                    "items": [
                        {
                            "kind": "task",
                            "text": "Revisar contratos",
                            "assignee": "Ana",
                            "due_date": "2026-11-25",
                            "evidence": "Ana deve revisar contratos até 2026-11-25.",
                        }
                    ]
                }
            ),
            "sent": True,
        }
        r4 = self.meetings(ActionProposal("meetings", "suggest", p1, "s"))
        self.assertEqual(r4.state, EffectState.CONFIRMED)
        self.assertEqual(len(self.meetings.get(self.meeting_id)["suggestions"]), 1)

    def test_fail_closed_without_workspace_and_toctou_refusal(self):
        bare = Meetings(self.meetings.directory, self.ai, profiles=self.profiles)
        self.assertEqual(bare.profile_options()["cloud_profiles"], [])
        with self.assertRaises(ValueError):
            bare.prepare_proposal(
                "draft", {"meeting_id": self.meeting_id, "profile_id": CLOUD["id"]}
            )

        _, params = self.meetings.prepare_proposal(
            "draft", {"meeting_id": self.meeting_id, "profile_id": CLOUD["id"]}
        )
        # Mutate profile model after preview -> refused before invoking worker.
        self.profiles.items[2] = {**CLOUD, "model": "gpt-4.1"}
        worker_called = []
        self.meetings.cloud_worker = lambda req: worker_called.append(req) or {"result": "x"}
        receipt = self.meetings(ActionProposal("meetings", "draft", params, "s"))
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertTrue(receipt.evidence.get("execution_skipped"))
        self.assertEqual(worker_called, [])

        # Restore profile, mutate transcript digest -> refused before invoking worker.
        self.profiles.items[2] = CLOUD
        tampered = {**params, "transcript_digest": hashlib.sha256(b"other").hexdigest()}
        receipt2 = self.meetings(ActionProposal("meetings", "suggest", tampered, "s"))
        self.assertEqual(receipt2.state, EffectState.FAILED)
        self.assertTrue(receipt2.evidence.get("execution_skipped"))
        self.assertEqual(worker_called, [])


class MeetingProfileAPITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.catalog = ProjectCatalog(self.root / "projects")
        self.ws = self.catalog.workspace()
        self.registry = CapabilityRegistry(["meetings", "ai_providers", "cloud_ai", "notes"])
        self.registry.publish(CapabilityStatus("meetings", CapabilityState.READY, "ok"))
        self.runtime = CoreRuntime(self.registry)
        self.ai_providers = AIProviders(
            self.ws,
            self.registry,
            self.runtime,
            worker=lambda req, cancel=None: {"ok": True},
        )
        self.ai = SimpleNamespace(
            value={"enabled": False, "url": "http://127.0.0.1:11434", "model": "base"}
        )
        self.meetings = Meetings(self.ws / "meetings", self.ai)
        self.runtime.register_executor("meetings", self.meetings)
        self.runtime.register_executor("ai_providers", self.ai_providers)
        self.backups = LocalBackupService(self.ws)
        self.server = LocalApiServer(
            self.runtime,
            self.registry,
            backups=self.backups,
            ai_providers=self.ai_providers,
            meetings=self.meetings,
            projects=self.catalog,
        )
        self.server.start()
        self.addCleanup(self.server.stop)
        save = ActionProposal(
            "meetings",
            "save",
            {"title": "Sprint", "transcript": "Bruno deve testar até 2026-12-01."},
            "Salvar",
        )
        self.meetings(save)
        self.meeting_id = save.id
        # Seed profiles in project AI config without putting real keys on disk.
        self.ai_providers._save(
            {
                "version": 1,
                "default_id": "",
                "profiles": [OLLAMA, LLAMA, CLOUD],
            }
        )

    def api(self, path, payload=None):
        req = Request(
            self.server.url + path,
            data=None if payload is None else json.dumps(payload).encode(),
            headers={
                "Authorization": "Bearer " + self.server.token,
                "Content-Type": "application/json",
            },
            method="GET" if payload is None else "POST",
        )
        try:
            with urlopen(req, timeout=3) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            with exc:
                return exc.code, json.load(exc)

    def test_get_meetings_lists_sanitized_profiles_and_cloud_proposal_gates_execution(self):
        code, data = self.api("/v1/meetings")
        self.assertEqual(code, 200)
        self.assertEqual(len(data["ollama_profiles"]), 1)
        self.assertEqual(len(data["llama_profiles"]), 1)
        self.assertEqual(len(data["cloud_profiles"]), 1)
        self.assertNotIn("key", json.dumps(data))

        seen = []

        def fake_worker(req):
            seen.append(req)
            return {"result": "Ata aprovada por HTTP", "sent": True}

        self.meetings.cloud_worker = fake_worker
        code, proposal = self.api(
            "/v1/meeting-proposals",
            {"action": "draft", "meeting_id": self.meeting_id, "profile_id": CLOUD["id"]},
        )
        self.assertEqual(code, 201)
        self.assertIn("ATENÇÃO — ENVIO PARA FORA DO COMPUTADOR", proposal["proposal"]["summary"])
        self.assertIn("33 caracteres", proposal["proposal"]["summary"])
        self.assertIn(CLOUD["url"], proposal["proposal"]["summary"])
        self.assertEqual(seen, [])

        status, receipt = self.api(
            f"/v1/note-proposals/{proposal['approval_id']}/confirm",
            {"token": proposal["token"]},
        )
        self.assertEqual(status, 200)
        self.assertEqual(receipt["state"], "confirmed")
        self.assertEqual(len(seen), 1)
        self.assertEqual(self.meetings.get(self.meeting_id)["draft"], "Ata aprovada por HTTP")

        # One-use token cannot replay.
        replay, _ = self.api(
            f"/v1/note-proposals/{proposal['approval_id']}/confirm",
            {"token": proposal["token"]},
        )
        self.assertEqual(replay, 422)

    def test_backup_restore_and_project_switch_invalidate_pending_meeting_proposals(self):
        archive = self.backups.create(self.root / "backup.zip")
        code, p_restore = self.api(
            "/v1/meeting-proposals",
            {"action": "suggest", "meeting_id": self.meeting_id, "profile_id": LLAMA["id"]},
        )
        self.assertEqual(code, 201)
        self.assertEqual(self.api("/v1/backups/restore", {"path": str(archive)})[0], 200)
        self.assertEqual(
            self.api(
                f"/v1/note-proposals/{p_restore['approval_id']}/confirm",
                {"token": p_restore["token"]},
            )[0],
            422,
        )

        code, p_switch = self.api(
            "/v1/meeting-proposals",
            {"action": "draft", "meeting_id": self.meeting_id, "profile_id": CLOUD["id"]},
        )
        self.assertEqual(code, 201)
        other = self.catalog.create("Outro projeto")
        self.assertEqual(self.api("/v1/projects/activate", {"project_id": other.id})[0], 200)
        self.assertEqual(
            self.api(
                f"/v1/note-proposals/{p_switch['approval_id']}/confirm",
                {"token": p_switch["token"]},
            )[0],
            422,
        )
