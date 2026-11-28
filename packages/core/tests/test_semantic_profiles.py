import json
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core import edit_model
from jarvis_core.ai_providers import AIProviders
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.local_api import LocalApiServer
from jarvis_core.memory import LocalMemoryIndex
from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.receipts import EffectState
from jarvis_core.runtime import CoreRuntime
from jarvis_core.semantic_memory import SemanticMemory
from jarvis_core.tasks import LocalTaskExecutor
from regression_helpers import OfflineCase, proposal
from test_developer_llama import CLOUD, LLAMA, OLLAMA, Opener
from test_research_cloud import NVIDIA
from test_research_llama import Profiles

LLAMA_MODELS = {"data": [{"id": "nomic-embed-v1.5.gguf"}]}
LLAMA_MODELS_OTHER = {"data": [{"id": "bge-small.gguf"}]}


class SemanticProfileTests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.notes = LocalNoteExecutor(self.root / "notes")
        self.tasks = LocalTaskExecutor(self.root / "tasks")
        self.memory = LocalMemoryIndex(self.root / "memory.sqlite3")
        self.profiles = Profiles(OLLAMA, LLAMA, CLOUD, NVIDIA)
        self.service = SemanticMemory(self.root, self.memory, profiles=self.profiles)
        self.addCleanup(self.service.close)
        self.assertEqual(
            self.service(
                proposal(
                    "semantic",
                    "save",
                    {
                        "settings": {
                            "enabled": True,
                            "url": "http://127.0.0.1:11434",
                            "model": "embed",
                        }
                    },
                )
            ).state,
            EffectState.CONFIRMED,
        )

    def _add_note(self, content):
        p = proposal("notes", "create", {"content": content})
        self.assertEqual(self.notes(p).state, EffectState.CONFIRMED)
        self.memory.refresh(self.notes, self.tasks, ())
        return "note:" + p.id

    def test_llama_embed_client_orders_by_index_and_rejects_bad_payloads(self):
        opener = Opener(
            {
                "data": [
                    {"index": 1, "embedding": [0.0, 1.0]},
                    {"index": 0, "embedding": [1.0, 0.0]},
                ]
            }
        )
        vectors = edit_model.llama_embed(LLAMA, ["um", "dois"], opener=opener)
        self.assertEqual(vectors, [[1.0, 0.0], [0.0, 1.0]])
        req = opener.requests[0][0]
        self.assertEqual(req.full_url, "http://127.0.0.1:8080/v1/embeddings")
        for bad_target in (CLOUD, OLLAMA):
            with self.assertRaises(ValueError):
                edit_model.llama_embed(bad_target, ["um"], opener=Opener())
        for bad_body in (
            {"data": [{"index": 0, "embedding": [1.0]}]},
            {"data": [{"index": 0, "embedding": [1.0]}, {"index": 0, "embedding": [2.0]}]},
            {"data": [{"index": 2, "embedding": [1.0]}, {"index": 0, "embedding": [2.0]}]},
        ):
            with self.assertRaises(ValueError):
                edit_model.llama_embed(LLAMA, ["um", "dois"], opener=Opener(bad_body))
        with self.assertRaises(ValueError):
            edit_model.llama_embed(
                LLAMA,
                ["um"],
                opener=Opener(HTTPError("u", 500, "err", {}, BytesIO(b""))),
            )

    def test_cloud_profiles_are_never_listed_and_hard_refused_without_network(self):
        status = self.service.status()
        self.assertTrue(status["cloud_blocked"])
        self.assertEqual(status["blocked_cloud_count"], 2)
        self.assertEqual([p["id"] for p in status["ollama_profiles"]], [OLLAMA["id"]])
        self.assertEqual([p["id"] for p in status["llama_profiles"]], [LLAMA["id"]])
        note_id = self._add_note("Dado pessoal confidencial")
        with patch("jarvis_core.semantic_memory.OllamaClient") as ollama_cls:
            for prof in (CLOUD, NVIDIA):
                with self.subTest(provider=prof["provider"]):
                    with self.assertRaises(ValueError) as ctx_b:
                        self.service.preview("build", [note_id], profile_id=prof["id"])
                    self.assertIn("nuvem são recusados", str(ctx_b.exception))
                    with self.assertRaises(ValueError) as ctx_q:
                        self.service.preview("query", "confidencial", profile_id=prof["id"])
                    self.assertIn("nuvem são recusados", str(ctx_q.exception))
        ollama_cls.assert_not_called()

    def test_llama_cpp_embeddings_build_query_and_isolate_bindings(self):
        n1 = self._add_note("Arquitetura de segurança e cofre local.")
        n2 = self._add_note("Lista simples de compras da semana.")
        real_id = edit_model.llama_identity
        real_embed = edit_model.llama_embed
        opener = Opener(
            LLAMA_MODELS,
            LLAMA_MODELS,
            {
                "data": [
                    {"index": 0, "embedding": [1.0, 0.0]},
                    {"index": 1, "embedding": [0.0, 1.0]},
                ]
            },
            LLAMA_MODELS,
            LLAMA_MODELS,
            LLAMA_MODELS,
            {"data": [{"index": 0, "embedding": [1.0, 0.0]}]},
            LLAMA_MODELS,
        )
        with (
            patch("jarvis_core.semantic_memory.OllamaClient") as ollama_cls,
            patch(
                "jarvis_core.edit_model.llama_identity",
                side_effect=lambda *a, **kw: real_id(*a, opener=opener, **kw),
            ),
            patch(
                "jarvis_core.edit_model.llama_embed",
                side_effect=lambda *a, **kw: real_embed(*a, opener=opener, **kw),
            ),
        ):
            preview = self.service.preview("build", [n1, n2], profile_id=LLAMA["id"])
            self.assertEqual(preview["engine"], "llama_cpp")
            summary = self.service.summary(
                "build",
                {"request_id": preview["request_id"], "payload_hash": preview["payload_hash"]},
            )
            self.assertIn("llama.cpp local", summary)
            self.assertIn("Sem nuvem", summary)
            receipt = self.service(
                proposal(
                    "semantic",
                    "build",
                    {"request_id": preview["request_id"], "payload_hash": preview["payload_hash"]},
                )
            )
            self.assertEqual(receipt.state, EffectState.DISPATCHED)
            self.join(self.service)
            self.assertEqual(self.service.status()["count"], 2)

            q_preview = self.service.preview("query", "segurança", profile_id=LLAMA["id"])
            self.service(
                proposal(
                    "semantic",
                    "query",
                    {
                        "request_id": q_preview["request_id"],
                        "payload_hash": q_preview["payload_hash"],
                    },
                )
            )
            self.join(self.service)
        ollama_cls.assert_not_called()
        results = self.service.status()["results"]
        self.assertEqual([item["id"] for item in results], [n1, n2])
        self.assertAlmostEqual(results[0]["score"], 1.0)

        # Querying under an Ollama profile ignores vectors bound to the llama.cpp profile.
        with patch("jarvis_core.semantic_memory.OllamaClient") as ollama_cls:
            ollama_cls.return_value.model_identity.return_value = {
                "name": "qwen3:4b",
                "digest": "c" * 64,
            }
            oq = self.service.preview("query", "segurança", profile_id=OLLAMA["id"])
            self.service(
                proposal(
                    "semantic",
                    "query",
                    {"request_id": oq["request_id"], "payload_hash": oq["payload_hash"]},
                )
            )
            self.join(self.service)
        self.assertEqual(self.service.status()["state"], "failed")
        self.assertEqual(self.service.status()["results"], [])

    def test_profile_change_between_preview_and_run_rejects_and_api_blocks_cloud(self):
        note_id = self._add_note("Nota privada")
        real_id = edit_model.llama_identity
        with patch(
            "jarvis_core.edit_model.llama_identity",
            side_effect=lambda *a, **kw: real_id(*a, opener=Opener(LLAMA_MODELS), **kw),
        ):
            preview = self.service.preview("build", [note_id], profile_id=LLAMA["id"])
        self.profiles.items[1] = {**LLAMA, "model": "other-embed"}
        receipt = self.service(
            proposal(
                "semantic",
                "build",
                {"request_id": preview["request_id"], "payload_hash": preview["payload_hash"]},
            )
        )
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertTrue(receipt.evidence.get("execution_skipped"))

        # HTTP API refuses cloud profile on /v1/semantic/preview.
        registry = CapabilityRegistry(["semantic", "ai_providers", "cloud_ai", "memory"])
        runtime = CoreRuntime(registry)
        providers = AIProviders(self.root, registry, runtime)
        providers._save(
            {"version": 1, "default_id": "", "profiles": [OLLAMA, LLAMA, CLOUD, NVIDIA]}
        )
        local_semantic = SemanticMemory(self.root, self.memory)
        self.addCleanup(local_semantic.close)
        runtime.register_executor("semantic", local_semantic)
        server = LocalApiServer(
            runtime,
            registry,
            semantic=local_semantic,
            ai_providers=providers,
            memory=self.memory,
            notes=self.notes,
            tasks=self.tasks,
            backups=LocalBackupService(self.root),
        )
        server.start()
        self.addCleanup(server.stop)
        for prof in (CLOUD, NVIDIA):
            req = Request(
                server.url + "/v1/semantic/preview",
                data=json.dumps(
                    {"action": "query", "query": "privado", "profile_id": prof["id"]}
                ).encode(),
                headers={
                    "Authorization": "Bearer " + server.token,
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            with self.assertRaises(HTTPError) as exc_info:
                urlopen(req, timeout=3)
            with exc_info.exception as exc:
                self.assertEqual(exc.code, 422)
                self.assertIn("nuvem são recusados", json.load(exc)["message"])
