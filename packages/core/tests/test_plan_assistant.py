import json
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from regression_helpers import FakeMCP, OfflineCase, proposal
from jarvis_core.plan_assistant import PlanAssistant
from jarvis_core.receipts import EffectState


class PlanAssistantRegressionTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.mcp = FakeMCP()
        self.ai = SimpleNamespace(
            value={"enabled": True, "model": "local", "url": "http://127.0.0.1:11434"}
        )
        self.service = PlanAssistant(self.mcp, self.ai)
        self.addCleanup(self.service.close)
        adapter = patch("jarvis_core.plan_assistant.OllamaClient")
        self.client = adapter.start()
        self.addCleanup(adapter.stop)
        self.draft = {
            "title": "Rascunho",
            "steps": [{"server": "demo", "tool": "echo", "arguments": {"text": "fictício"}}],
            "questions": [],
        }
        self.client.return_value.generate.return_value = json.dumps(self.draft)

    def prepare(self):
        return self.service.preview("Objetivo fictício", [{"server": "demo", "tool": "echo"}])

    def start(self, preview=None):
        preview = preview or self.prepare()
        return self.service(
            proposal(
                "planner", "generate", {key: preview[key] for key in ("request_id", "payload_hash")}
            )
        )

    def test_preview_does_not_generate_and_requires_explicit_distinct_selection(self):
        preview = self.prepare()
        self.assertIn("Objetivo fictício", preview["goal"])
        self.client.assert_not_called()
        with self.assertRaises(ValueError):
            self.service.preview("x", [])
        with self.assertRaises(ValueError):
            self.service.preview("x", [{"server": "demo", "tool": "echo"}] * 2)

    def test_changed_ai_or_catalog_rejects_before_inference(self):
        for target in ("configuration", "binding"):
            with self.subTest(target=target):
                preview = self.prepare()
                if target == "configuration":
                    self.ai.value["model"] = "changed"
                else:
                    self.mcp.binding["schema"] = "changed"
                self.assertEqual(self.start(preview).state, EffectState.FAILED)
        self.client.assert_not_called()

    def test_unselected_tools_or_invalid_arguments_never_produce_a_draft(self):
        for step in (
            {"server": "other", "tool": "echo", "arguments": {}},
            {"server": "demo", "tool": "echo", "arguments": {"text": 12}},
        ):
            with self.subTest(step=step):
                self.client.return_value.generate.return_value = json.dumps(
                    {**self.draft, "steps": [step]}
                )
                self.assertEqual(self.start().state, EffectState.DISPATCHED)
                self.join(self.service)
                self.assertEqual(self.service.status()["state"], "failed")
                self.assertIsNone(self.service.status()["draft"])
        self.assertEqual(self.mcp.prepared, [])

    def test_valid_output_is_only_a_draft_and_preview_cannot_be_reused(self):
        preview = self.prepare()
        self.assertEqual(self.start(preview).state, EffectState.DISPATCHED)
        self.join(self.service)
        self.assertEqual(self.service.status()["draft"], self.draft)
        self.assertEqual(self.start(preview).state, EffectState.FAILED)
        self.assertEqual(self.mcp.prepared, [])
        self.assertFalse((self.root / "plans.json").exists())
        _, arguments = self.client.return_value.generate.call_args
        self.assertEqual(arguments["context"], preview["catalog"])

    def test_discard_during_generation_does_not_publish_late_output(self):
        entered, release = Event(), Event()
        self.addCleanup(release.set)

        def generate(*args, **kwargs):
            entered.set()
            if not release.wait(3):
                raise TimeoutError()
            return json.dumps(self.draft)

        self.client.return_value.generate.side_effect = generate
        self.start()
        self.assertTrue(entered.wait(3))
        self.service.discard()
        release.set()
        self.join(self.service)
        self.assertIsNone(self.service.status()["draft"])
        self.assertEqual(self.service.status()["state"], "cancelled")

    def test_expired_or_discarded_preview_never_calls_model(self):
        preview = self.prepare()
        with patch("jarvis_core.plan_assistant.time.monotonic", return_value=float("inf")):
            self.assertEqual(self.start(preview).state, EffectState.FAILED)
        self.service.discard()
        self.assertEqual(self.start(preview).state, EffectState.FAILED)
        self.client.assert_not_called()
