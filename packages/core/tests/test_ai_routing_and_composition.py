import json
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core import ai_worker, edit_model, meeting_worker
from jarvis_core.ai_protocol import CLOUD as CLOUD_URLS
from jarvis_core.ai_protocol import SYSTEM
from jarvis_core.ai_providers import AIProviders, WorkerError
from jarvis_core.ai_routing import suggest_route
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.local_api import LocalApiServer
from jarvis_core.plan_assistant import PlanAssistant
from jarvis_core.receipts import EffectState
from jarvis_core.runtime import CoreRuntime
from regression_helpers import FakeMCP, OfflineCase, proposal
from test_ai_providers import SECRET as AI_SECRET
from test_ai_providers import Vault
from test_developer_llama import CLOUD, LLAMA, OLLAMA, Opener, completion
from test_research_cloud import NVIDIA, SECRET, FakeVault
from test_research_llama import Profiles


class RichMCP(FakeMCP):
    def __init__(self):
        super().__init__()
        self.catalog = {
            "files": {
                "tools": [
                    {
                        "name": "read_document",
                        "description": "Lê documento markdown ou contrato local.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"path": {"type": "string"}},
                            "required": ["path"],
                            "additionalProperties": False,
                        },
                    },
                    {
                        "name": "send_email",
                        "description": "Envia e-mail externo.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"recipient": {"type": "string"}},
                            "required": ["recipient"],
                            "additionalProperties": False,
                        },
                    },
                ]
            },
            "demo": {
                "tools": [
                    {
                        "name": "echo",
                        "description": "Retorna texto de depuração.",
                        "inputSchema": self.schema,
                    }
                ]
            },
        }

    def read(self):
        return {"catalog": self.catalog}

    def definition(self, server, tool):
        for item in self.catalog.get(server, {}).get("tools", ()):
            if item["name"] == tool:
                return dict(self.binding), dict(item["inputSchema"])
        raise ValueError("Tool not found")

    def drain_audit(self, callback):
        return None

    def close(self):
        return None


class AIRoutingTests(OfflineCase):
    def test_sensitive_tasks_and_secret_keywords_never_recommend_cloud(self):
        profiles = [OLLAMA, LLAMA, CLOUD, NVIDIA]
        for kind in ("vision", "embeddings"):
            with self.subTest(task_kind=kind):
                result = suggest_route(
                    kind, "Analisar item", profiles, local_ai_ready=True, default_id=CLOUD["id"]
                )
                self.assertTrue(result["sensitive_local_only"])
                self.assertFalse(result["cloud"])
                self.assertFalse(result["requires_cloud_review"])
                self.assertTrue(all(not c["cloud"] for c in result["candidates"]))

        sensitive = suggest_route(
            "chat",
            "Resuma meu contrato bancário privado com cpf 123 e senha.",
            [CLOUD, NVIDIA],
            local_ai_ready=False,
            default_id=CLOUD["id"],
        )
        self.assertTrue(sensitive["sensitive_local_only"])
        self.assertEqual(sensitive["provider"], "none")
        self.assertEqual(sensitive["candidates"], [])

    def test_domain_matching_and_non_sensitive_cloud_suggestion_flag_review(self):
        code_llama = {**LLAMA, "name": "Qwen Coder", "model": "qwen2.5-coder-7b"}
        res = suggest_route(
            "code",
            "Refatore esta função pequena em Python.",
            [OLLAMA, code_llama, CLOUD],
            local_ai_ready=True,
        )
        self.assertEqual(res["suggested_profile_id"], code_llama["id"])
        self.assertFalse(res["cloud"])

        long_non_sensitive = "Analisar arquitetura distribuída " + ("e requisitos " * 20)
        complex_res = suggest_route(
            "research",
            long_non_sensitive,
            [OLLAMA, CLOUD],
            local_ai_ready=True,
        )
        self.assertEqual(complex_res["suggested_profile_id"], CLOUD["id"])
        self.assertTrue(complex_res["cloud"])
        self.assertTrue(complex_res["requires_cloud_review"])


class PlanAssistantProfileTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.mcp = RichMCP()
        self.profiles = Profiles(OLLAMA, LLAMA, CLOUD, NVIDIA)
        self.ai = SimpleNamespace(
            value={"enabled": False, "url": "http://127.0.0.1:11434", "model": "base"}
        )
        self.workspace = str(self.root / "proj")
        Path(self.workspace).mkdir()
        self.planner = PlanAssistant(
            self.mcp,
            self.ai,
            profiles=self.profiles,
            ai_workspace=lambda: self.workspace,
        )
        self.addCleanup(self.planner.close)

    def test_suggest_tools_ranks_matches_without_selecting_or_calling_mcp(self):
        out = self.planner.suggest_tools("Preciso ler um contrato e checar o path")
        self.assertEqual(self.mcp.prepared, [])
        self.assertGreaterEqual(len(out["suggestions"]), 1)
        self.assertEqual(out["suggestions"][0]["server"], "files")
        self.assertEqual(out["suggestions"][0]["tool"], "read_document")
        self.assertIn("sugestão", out["notice"].casefold())

    def test_planner_supports_ollama_and_llama_profiles_and_blocks_cloud_without_workspace(self):
        bare = PlanAssistant(self.mcp, self.ai, profiles=self.profiles)
        self.addCleanup(bare.close)
        self.assertEqual(bare.status()["cloud_profiles"], [])
        with self.assertRaises(ValueError):
            bare.preview(
                "Ler", [{"server": "files", "tool": "read_document"}], profile_id=CLOUD["id"]
            )

        draft = {
            "title": "Ler contrato",
            "steps": [{"server": "files", "tool": "read_document", "arguments": {"path": "a.md"}}],
            "questions": [],
        }
        opener = Opener(completion(json.dumps(draft)))
        real_complete = edit_model.llama_complete
        with (
            patch("jarvis_core.plan_assistant.OllamaClient") as ollama_cls,
            patch(
                "jarvis_core.edit_model.llama_complete",
                side_effect=lambda *a, **kw: real_complete(*a, opener=opener, **kw),
            ),
        ):
            preview = self.planner.preview(
                "Ler arquivo",
                [{"server": "files", "tool": "read_document"}],
                profile_id=LLAMA["id"],
            )
            self.assertEqual(preview["engine"], "llama_cpp")
            self.assertFalse(preview["cloud"])
            receipt = self.planner(
                proposal(
                    "planner",
                    "generate",
                    {"request_id": preview["request_id"], "payload_hash": preview["payload_hash"]},
                )
            )
            self.assertEqual(receipt.state, EffectState.DISPATCHED)
            self.join(self.planner)
        ollama_cls.assert_not_called()
        self.assertEqual(self.planner.status()["draft"], draft)

    def test_planner_cloud_preview_worker_toctou_and_honest_error_states(self):
        draft = {
            "title": "Eco",
            "steps": [{"server": "demo", "tool": "echo", "arguments": {"text": "ok"}}],
            "questions": [],
        }
        vault = FakeVault({(ai_worker.service(self.workspace, NVIDIA), "api-key"): SECRET})
        nv_opener = Opener(completion(json.dumps(draft)))
        self.planner.cloud_worker = lambda req: meeting_worker.execute_request(
            req,
            vault=vault,
            cloud_http=lambda p, s, u, k, **kw: edit_model.cloud_complete(
                p, s, u, k, opener=nv_opener, **kw
            ),
        )
        preview = self.planner.preview(
            "Testar echo", [{"server": "demo", "tool": "echo"}], profile_id=NVIDIA["id"]
        )
        self.assertTrue(preview["cloud"])
        self.assertIn("ATENÇÃO — ENVIO PARA FORA DO COMPUTADOR", preview["effect"])
        summary = self.planner.summary(preview["request_id"], preview["payload_hash"])
        self.assertIn("ATENÇÃO — ENVIO PARA FORA DO COMPUTADOR", summary)
        self.assertIn(NVIDIA["url"], summary)

        # Confirm once via NVIDIA worker.
        self.assertEqual(
            self.planner(
                proposal(
                    "planner",
                    "generate",
                    {"request_id": preview["request_id"], "payload_hash": preview["payload_hash"]},
                )
            ).state,
            EffectState.DISPATCHED,
        )
        self.join(self.planner)
        self.assertEqual(self.planner.status()["draft"], draft)
        self.assertTrue(self.planner.status()["cloud"])

        # Pre-send failure (missing key) => FAILED with execution_skipped=True.
        self.planner.cloud_worker = lambda req: meeting_worker.execute_request(
            req, vault=FakeVault({})
        )
        p_pre = self.planner.preview(
            "Testar echo", [{"server": "demo", "tool": "echo"}], profile_id=NVIDIA["id"]
        )
        self.planner(
            proposal(
                "planner",
                "generate",
                {"request_id": p_pre["request_id"], "payload_hash": p_pre["payload_hash"]},
            )
        )
        self.join(self.planner)
        self.assertEqual(self.planner._receipts[-1][1].state, EffectState.FAILED)
        self.assertTrue(self.planner._receipts[-1][1].evidence.get("execution_skipped"))

        # HTTP 401 refusal => FAILED without execution_skipped.
        self.planner.cloud_worker = lambda req: meeting_worker.execute_request(
            req,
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
        p_401 = self.planner.preview(
            "Testar echo", [{"server": "demo", "tool": "echo"}], profile_id=NVIDIA["id"]
        )
        self.planner(
            proposal(
                "planner",
                "generate",
                {"request_id": p_401["request_id"], "payload_hash": p_401["payload_hash"]},
            )
        )
        self.join(self.planner)
        self.assertEqual(self.planner._receipts[-1][1].state, EffectState.FAILED)
        self.assertEqual(self.planner._receipts[-1][1].evidence, {})

        # Unselected tool / post-send invalid JSON after cloud send => UNCERTAIN.
        bad_draft = {
            "title": "Inválido",
            "steps": [{"server": "other", "tool": "hack", "arguments": {}}],
            "questions": [],
        }
        self.planner.cloud_worker = lambda req: {"result": json.dumps(bad_draft), "sent": True}
        p_bad = self.planner.preview(
            "Testar echo", [{"server": "demo", "tool": "echo"}], profile_id=NVIDIA["id"]
        )
        self.planner(
            proposal(
                "planner",
                "generate",
                {"request_id": p_bad["request_id"], "payload_hash": p_bad["payload_hash"]},
            )
        )
        self.join(self.planner)
        self.assertEqual(self.planner._receipts[-1][1].state, EffectState.UNCERTAIN)
        self.assertIsNone(self.planner.status()["draft"])

        # Profile mutation before confirm => pre-send FAILED.
        p_toc = self.planner.preview(
            "Testar echo", [{"server": "demo", "tool": "echo"}], profile_id=NVIDIA["id"]
        )
        self.profiles.items[3] = {**NVIDIA, "model": "changed"}
        rec_toc = self.planner(
            proposal(
                "planner",
                "generate",
                {"request_id": p_toc["request_id"], "payload_hash": p_toc["payload_hash"]},
            )
        )
        self.assertEqual(rec_toc.state, EffectState.FAILED)
        self.assertTrue(rec_toc.evidence.get("execution_skipped"))


class CompositionAndRoutingAPITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.registry = CapabilityRegistry(
            ["ai_providers", "cloud_ai", "planner", "plans", "mcp", "meetings"]
        )
        self.registry.publish(CapabilityStatus("ai_providers", CapabilityState.READY, "ok"))
        self.runtime = CoreRuntime(self.registry)
        self.vault, self.calls, self.generations = Vault(), [], []
        self.failure = None

        def worker(request, *, cancel=None):
            self.calls.append(dict(request))
            if self.failure is not None:
                raise WorkerError(self.failure)

            def generate(value, prompt, key):
                self.generations.append((value["id"], prompt))
                return f"Saída sintética de {value['name']}."

            return ai_worker.operate(request, vault=self.vault, http=generate)

        self.ai = AIProviders(self.root, self.registry, self.runtime, worker=worker)
        self.addCleanup(self.ai.close)
        self.runtime.register_executor("ai_providers", self.ai)
        self.local_ai = SimpleNamespace(
            value={"enabled": True, "url": "http://127.0.0.1:11434", "model": "qwen3:4b"}
        )
        self.mcp = RichMCP()
        self.planner = PlanAssistant(self.mcp, self.local_ai)
        self.addCleanup(self.planner.close)
        self.runtime.register_executor("planner", self.planner)
        self.server = LocalApiServer(
            self.runtime,
            self.registry,
            ai_providers=self.ai,
            local_ai=self.local_ai,
            planner=self.planner,
            mcp=self.mcp,
            backups=LocalBackupService(self.root),
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def _add_profile(self, name, provider, model):
        review = self.ai.prepare(
            "save",
            {
                "name": name,
                "provider": provider,
                "model": model,
                "url": CLOUD_URLS.get(provider, "http://127.0.0.1:8080"),
                "key": AI_SECRET if provider in CLOUD_URLS else "",
            },
        )
        receipt = self.ai(
            proposal(
                "ai_providers",
                "apply",
                {k: review[k] for k in ("request_id", "payload_hash")},
            )
        )
        if receipt.state == EffectState.DISPATCHED:
            self.ai._thread.join(2)
            self.ai.drain_audit(self.runtime.record_scheduled_effect)
        return self.ai.snapshot()["profiles"][-1]["id"]

    def _req(self, path, payload=None):
        req = Request(
            self.server.url
            + path
            + (f"?project_id={self.root.name}" if payload is None else ""),
            data=None
            if payload is None
            else json.dumps({"project_id": self.root.name, **payload}).encode(),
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

    def test_two_stage_composition_and_routing_endpoints(self):
        local_id = self._add_profile("Local Qwen", "llama_cpp", "qwen2.5-coder")
        cloud_id = self._add_profile("Cloud Revisor", "openai", "gpt-4.1-mini")

        # Suggest route over HTTP: never dispatches worker or writes history.
        code, route = self._req(
            "/v1/ai-providers/suggest-route",
            {"task_kind": "vision", "text": "Descrever foto do documento"},
        )
        self.assertEqual(code, 200)
        self.assertTrue(route["sensitive_local_only"])
        self.assertFalse(route["cloud"])
        self.assertEqual(self.generations, [])

        # Suggest MCP tools over HTTP: never executes MCP.
        code, tools = self._req(
            "/v1/plan-assistant/suggest-tools", {"goal": "Ler contrato no path informado"}
        )
        self.assertEqual(code, 200)
        self.assertEqual(tools["suggestions"][0]["tool"], "read_document")
        self.assertEqual(self.mcp.prepared, [])

        # Stage 1: chat with Local Qwen (records last_output, never triggers Stage 2).
        _, p1 = self._req(
            "/v1/ai-providers/preview",
            {"action": "chat", "profile_id": local_id, "text": "Resuma o plano"},
        )
        _, a1 = self._req(
            "/v1/ai-providers/proposals",
            {k: p1[k] for k in ("request_id", "payload_hash")},
        )
        self._req(f"/v1/note-proposals/{a1['approval_id']}/confirm", {"token": a1["token"]})
        self.ai._thread.join(2)
        _, job1 = self._req("/v1/ai-providers/job")
        self.assertEqual(job1["job"]["receipt"]["state"], "confirmed")
        self.assertEqual(len(self.generations), 1)
        last = job1["last_output"]
        self.assertIn("Local Qwen", last["text"])

        # Length > 4000 combined in compose is refused pre-preview.
        err_len, _ = self._req(
            "/v1/ai-providers/preview",
            {
                "action": "compose",
                "profile_id": cloud_id,
                "mode": "review",
                "source_text": "x" * 3950,
                "instruction": "revise",
            },
        )
        self.assertEqual(err_len, 422)

        # Stage 2: reviewed compose using stage1_id against Cloud Revisor.
        code, p2 = self._req(
            "/v1/ai-providers/preview",
            {
                "action": "compose",
                "profile_id": cloud_id,
                "mode": "review",
                "stage1_id": last["id"],
                "instruction": "Aponte omissões.",
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(p2["preview"]["system"], SYSTEM)
        self.assertIn("ATENÇÃO — ENVIO PARA FORA DO COMPUTADOR", p2["preview"]["effect"])
        self.assertIn("DADO NÃO CONFIÁVEL", p2["preview"]["text"])
        self.assertIn(last["text"], p2["preview"]["text"])

        _, a2 = self._req(
            "/v1/ai-providers/proposals",
            {k: p2[k] for k in ("request_id", "payload_hash")},
        )
        self._req(f"/v1/note-proposals/{a2['approval_id']}/confirm", {"token": a2["token"]})
        self.ai._thread.join(2)
        _, job2 = self._req("/v1/ai-providers/job")
        self.assertEqual(job2["job"]["receipt"]["state"], "confirmed")
        self.assertIn("Composição (revisão crítica)", self.runtime.recent_messages()[-1].content)
        self.assertEqual(len(self.generations), 2)

        # Post-send failure during compose => UNCERTAIN without fallback.
        self.failure = True
        _, p3 = self._req(
            "/v1/ai-providers/preview",
            {
                "action": "compose",
                "profile_id": cloud_id,
                "mode": "compare",
                "source_text": "Texto simples para comparar",
            },
        )
        _, a3 = self._req(
            "/v1/ai-providers/proposals",
            {k: p3[k] for k in ("request_id", "payload_hash")},
        )
        self._req(f"/v1/note-proposals/{a3['approval_id']}/confirm", {"token": a3["token"]})
        self.ai._thread.join(2)
        _, job3 = self._req("/v1/ai-providers/job")
        self.assertEqual(job3["job"]["receipt"]["state"], "uncertain")

        # Full discard clears last_output.
        self.ai.discard()
        self.assertIsNone(self.ai.status()["last_output"])
