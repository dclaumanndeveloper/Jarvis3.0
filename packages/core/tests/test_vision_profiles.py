import json
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core import edit_model
from jarvis_core.ai_providers import AIProviders
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState
from jarvis_core.local_api import LocalApiServer
from jarvis_core.receipts import EffectState
from jarvis_core.runtime import CoreRuntime
from jarvis_core.vision import LocalVision, digest
from regression_helpers import OfflineCase, proposal
from test_developer_llama import CLOUD, LLAMA, OLLAMA, Opener, completion
from test_research_cloud import NVIDIA
from test_research_llama import Profiles
from test_vision import FakeVisionClient, png

MODELS_OK = {"data": [{"id": "qwen2.5-vl-local.gguf"}]}
MODELS_ALT = {"data": [{"id": "other-vl.gguf"}]}


class VisionProfileTests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.registry = CapabilityRegistry(
            ["vision", "vision_settings", "ai_providers", "cloud_ai"]
        )
        self.profiles = Profiles(OLLAMA, LLAMA, CLOUD, NVIDIA)
        self.vision = LocalVision(self.root, self.registry, profiles=self.profiles)
        self.addCleanup(self.vision.close)
        settings = {"enabled": True, "url": "http://127.0.0.1:11434", "model": "visual"}
        self.assertEqual(
            self.vision(
                proposal(
                    "vision_settings",
                    "save",
                    {"settings": settings, "settings_hash": digest(self.vision.settings())},
                )
            ).state,
            EffectState.CONFIRMED,
        )

    def test_cloud_profiles_are_never_listed_and_hard_refused(self):
        status = self.vision.status()
        self.assertTrue(status["cloud_blocked"])
        self.assertEqual(status["blocked_cloud_count"], 2)
        self.assertEqual([item["id"] for item in status["ollama_profiles"]], [OLLAMA["id"]])
        self.assertEqual([item["id"] for item in status["llama_profiles"]], [LLAMA["id"]])
        with patch("jarvis_core.vision.OllamaClient") as ollama_cls:
            for prof in (CLOUD, NVIDIA):
                with self.subTest(provider=prof["provider"]), self.assertRaises(ValueError) as ctx:
                    self.vision.preview(png(), "Descreva a cena.", "file", profile_id=prof["id"])
                self.assertIn("nuvem são recusados", str(ctx.exception))
            self.profiles.items.append({**OLLAMA, "id": "e" * 32, "model": "gemma-cloud"})
            with self.assertRaises(ValueError):
                self.vision.preview(png(), "Descreva.", "file", profile_id="e" * 32)
        ollama_cls.assert_not_called()

    def test_ollama_profile_analysis_uses_profile_target(self):
        fake = FakeVisionClient()
        with patch("jarvis_core.vision.OllamaClient", return_value=fake) as factory:
            review = self.vision.preview(png(), "O que aparece?", "file", profile_id=OLLAMA["id"])
            self.assertEqual(review["engine"], "ollama_profile")
            self.assertEqual(review["profile_name"], OLLAMA["name"])
            self.assertEqual(review["target_model"], OLLAMA["model"])
            receipt = self.vision(
                proposal(
                    "vision",
                    "analyze",
                    {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
                )
            )
            self.assertEqual(receipt.state, EffectState.DISPATCHED)
            self.join(self.vision)
        self.assertEqual(factory.call_args.args[:2], (OLLAMA["url"], OLLAMA["model"]))
        self.assertEqual(self.vision.status()["result"]["kind"], "analysis")
        self.assertIn("Descrição sintética", self.vision.status()["result"]["text"])

    def test_llama_cpp_multimodal_analysis_pins_identity_and_refuses_toctou_change(self):
        real_id = edit_model.llama_identity
        real_desc = edit_model.llama_describe_image
        opener = Opener(
            MODELS_OK,
            MODELS_OK,
            completion("Objeto na mesa, incerto quanto à marca."),
            MODELS_OK,
        )
        with (
            patch("jarvis_core.vision.OllamaClient") as ollama_cls,
            patch(
                "jarvis_core.edit_model.llama_identity",
                side_effect=lambda *a, **kw: real_id(*a, opener=opener, **kw),
            ),
            patch(
                "jarvis_core.edit_model.llama_describe_image",
                side_effect=lambda *a, **kw: real_desc(*a, opener=opener, **kw),
            ),
        ):
            review = self.vision.preview(
                png(), "Descreva o objeto.", "camera", profile_id=LLAMA["id"]
            )
            self.assertEqual(review["engine"], "llama_cpp")
            self.assertEqual(review["identity"]["name"], "qwen2.5-vl-local.gguf")
            summary = self.vision.summary(
                "analyze",
                {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
            )
            self.assertIn("llama.cpp local", summary)
            self.assertIn("Sem nuvem", summary)
            self.assertEqual(len(opener.requests), 1)

            self.assertEqual(
                self.vision(
                    proposal(
                        "vision",
                        "analyze",
                        {
                            "request_id": review["request_id"],
                            "payload_hash": review["payload_hash"],
                        },
                    )
                ).state,
                EffectState.DISPATCHED,
            )
            self.join(self.vision)
        ollama_cls.assert_not_called()
        req = json.loads(opener.requests[2][0].data)
        self.assertEqual(req["messages"][1]["content"][1]["type"], "image_url")
        self.assertTrue(
            req["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
        )
        self.assertEqual(self.vision.status()["state"], "ready")
        self.assertEqual(
            self.vision.status()["result"]["text"],
            "Objeto na mesa, incerto quanto à marca.",
        )

        # Mutating the selected profile between preview and confirm rejects before dispatch.
        opener2 = Opener(MODELS_OK)
        with patch(
            "jarvis_core.edit_model.llama_identity",
            side_effect=lambda *a, **kw: real_id(*a, opener=opener2, **kw),
        ):
            review2 = self.vision.preview(png(), "Outro.", "file", profile_id=LLAMA["id"])
        self.profiles.items[1] = {**LLAMA, "model": "changed-model"}
        receipt = self.vision(
            proposal(
                "vision",
                "analyze",
                {"request_id": review2["request_id"], "payload_hash": review2["payload_hash"]},
            )
        )
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertTrue(receipt.evidence.get("execution_skipped"))
        self.assertEqual(self.registry.status("vision").state, CapabilityState.READY)

        # Identity change after send drops result cleanly.
        self.profiles.items[1] = LLAMA
        opener3 = Opener(MODELS_OK, MODELS_OK, completion("Resposta"), MODELS_ALT)
        with (
            patch(
                "jarvis_core.edit_model.llama_identity",
                side_effect=lambda *a, **kw: real_id(*a, opener=opener3, **kw),
            ),
            patch(
                "jarvis_core.edit_model.llama_describe_image",
                side_effect=lambda *a, **kw: real_desc(*a, opener=opener3, **kw),
            ),
        ):
            review3 = self.vision.preview(png(), "Teste.", "file", profile_id=LLAMA["id"])
            self.vision(
                proposal(
                    "vision",
                    "analyze",
                    {"request_id": review3["request_id"], "payload_hash": review3["payload_hash"]},
                )
            )
            self.join(self.vision)
        self.assertIsNone(self.vision.status()["result"])
        self.assertEqual(self.vision._receipts[-1][1].state, EffectState.UNCERTAIN)

    def test_api_refuses_cloud_vision_profile_even_over_http(self):
        runtime = CoreRuntime(self.registry)
        providers = AIProviders(self.root, self.registry, runtime)
        providers._save(
            {"version": 1, "default_id": "", "profiles": [OLLAMA, LLAMA, CLOUD, NVIDIA]}
        )
        local_vision = LocalVision(self.root, self.registry)
        self.addCleanup(local_vision.close)
        runtime.register_executor("vision", local_vision)
        runtime.register_executor("vision_settings", local_vision)
        local_vision(
            proposal(
                "vision_settings",
                "save",
                {
                    "settings": {
                        "enabled": True,
                        "url": "http://127.0.0.1:11434",
                        "model": "visual",
                    },
                    "settings_hash": digest(local_vision.settings()),
                },
            )
        )
        server = LocalApiServer(
            runtime,
            self.registry,
            vision=local_vision,
            ai_providers=providers,
            backups=LocalBackupService(self.root),
        )
        server.start()
        self.addCleanup(server.stop)

        def call(path, payload=None):
            req = Request(
                server.url + path + (f"?project_id={self.root.name}" if payload is None else ""),
                data=None
                if payload is None
                else json.dumps({**payload, "project_id": self.root.name}).encode(),
                headers={
                    "Authorization": "Bearer " + server.token,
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

        code, status = call("/v1/vision")
        self.assertEqual(code, 200)
        self.assertEqual(status["blocked_cloud_count"], 2)
        for prof_id in (CLOUD["id"], NVIDIA["id"]):
            err_code, err_body = call(
                "/v1/vision/preview",
                {"png": png(), "prompt": "Privado", "source": "file", "profile_id": prof_id},
            )
            self.assertEqual(err_code, 422)
            self.assertIn("nuvem são recusados", err_body["message"])
