from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from jarvis_core.autonomy import Autonomy
from jarvis_core.core_attach import probe, write_attach
from jarvis_core.nvidia_cloud import (
    DEFAULT_EMBED_MODEL,
    DEFAULT_VISION_MODEL,
    NvidiaCloudError,
    describe_image,
    embed_texts,
)
from jarvis_core.nvidia_consent import NvidiaConsent, NvidiaConsentError
from jarvis_core.receipts import EffectState
from jarvis_core.scheduler import GenericScheduler
from jarvis_core.scheduler_runtime import execute_scheduled


class ConsentAndSchedulerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

    def test_consent_starts_off_and_is_single_use(self) -> None:
        consent = NvidiaConsent(self.root)
        self.assertFalse(consent.allowed("chat"))
        review = consent.prepare("chat", True)
        self.assertTrue(consent.confirm(review["request_id"], review["payload_hash"])["chat"])
        with self.assertRaises(NvidiaConsentError):
            consent.confirm(review["request_id"], review["payload_hash"])
        consent.set_scope("chat", False)
        self.assertFalse(consent.allowed("chat"))

    def test_scheduler_runs_level_one_briefing_once(self) -> None:
        autonomy = Autonomy(self.root)
        scheduler = GenericScheduler(self.root, autonomy=autonomy, clock=lambda: 100.0)
        scheduler.create_task(
            "Briefing",
            "once",
            capability="morning_briefing",
            action="generate",
            run_at=90.0,
            parameters={"zone": "UTC"},
        )

        class Brief:
            def generate(self, **kwargs):
                return {"id": "b1"}

        calls = []

        def executor(task):
            receipt = execute_scheduled(task, briefing=Brief())
            calls.append(receipt.state)
            self.assertEqual(receipt.state, EffectState.CONFIRMED)

        outcomes = scheduler.run_due(now=100.0, executor=executor)
        self.assertEqual(outcomes[0]["status"], "executed")
        self.assertEqual(calls, [EffectState.CONFIRMED])
        self.assertEqual(scheduler.run_due(now=200.0, executor=executor), [])

    def test_uncertain_scheduler_effect_is_not_retried(self) -> None:
        autonomy = Autonomy(self.root)
        scheduler = GenericScheduler(self.root, autonomy=autonomy, clock=lambda: 50.0)
        scheduler.create_task(
            "Nota",
            "once",
            capability="notes",
            action="create",
            run_at=10.0,
            parameters={"content": "oi"},
        )

        def boom(task):
            raise RuntimeError("incerto")

        first = scheduler.run_due(now=50.0, executor=boom)
        self.assertEqual(first[0]["status"], "uncertain")
        self.assertEqual(scheduler.run_due(now=80.0, executor=boom), [])

    def test_attach_file_roundtrip_without_live_core(self) -> None:
        write_attach(self.root, "http://127.0.0.1:9", "token-de-teste", 1)
        self.assertIsNone(probe(self.root, timeout=0.2))
        saved = json.loads((self.root / "core-attach.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["url"], "http://127.0.0.1:9")

    def test_embed_rejects_rate_limit_without_fallback(self) -> None:
        class Boom:
            def open(self, request, timeout=0):
                from urllib.error import HTTPError
                raise HTTPError(request.full_url, 429, "slow", hdrs=None, fp=None)

        with self.assertRaises(NvidiaCloudError) as caught:
            embed_texts("k" * 16, ["olá"], opener=Boom())
        self.assertIn("Limite", str(caught.exception))

    def test_live_defaults_and_embedding_request_shape(self) -> None:
        self.assertEqual(DEFAULT_EMBED_MODEL, "nvidia/nemotron-3.5-embed-1b")
        self.assertEqual(DEFAULT_VISION_MODEL, "google/gemma-3-12b-it")
        captured = {}

        class Reply:
            def __init__(self, payload):
                self.payload = payload

            def read(self, _limit):
                return json.dumps(self.payload).encode()

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        class Capture:
            def open(self, request, timeout=0):
                captured["body"] = json.loads(request.data.decode())
                vector = [0.0] * 2047 + [1.0]
                return Reply({"data": [{"embedding": vector}]})

        vectors = embed_texts("k" * 16, ["olá"], input_type="query", opener=Capture())
        self.assertEqual(len(vectors[0]), 2048)
        self.assertEqual(captured["body"]["model"], DEFAULT_EMBED_MODEL)
        self.assertEqual(captured["body"]["input_type"], "query")
        self.assertEqual(captured["body"]["truncate"], "END")
        self.assertEqual(captured["body"]["modality"], "text")
        with self.assertRaises(NvidiaCloudError):
            embed_texts(
                "k" * 16,
                ["olá"],
                model="nvidia/llama-nemotron-embed-1b-v2",
                opener=Capture(),
            )

    def test_vision_request_and_reasoning_are_separated(self) -> None:
        captured = {}

        class Reply:
            def read(self, _limit):
                return json.dumps(
                    {
                        "choices": [
                            {
                                "finish_reason": "stop",
                                "message": {
                                    "role": "assistant",
                                    "content": "Uma mesa.",
                                    "reasoning_content": "raciocínio interno",
                                },
                            }
                        ]
                    }
                ).encode()

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        class Capture:
            def open(self, request, timeout=0):
                captured["body"] = json.loads(request.data.decode())
                return Reply()

        text = describe_image("k" * 16, "aaaa", "o que há?", opener=Capture())
        self.assertEqual(text, "Uma mesa.")
        self.assertEqual(captured["body"]["model"], DEFAULT_VISION_MODEL)
        self.assertEqual(captured["body"]["messages"][0]["role"], "user")
        self.assertNotIn("raciocínio", text)
        with self.assertRaises(NvidiaCloudError):
            describe_image(
                "k" * 16,
                "aaaa",
                "o que há?",
                model="nvidia/nemotron-nano-12b-v2-vl",
                opener=Capture(),
            )


if __name__ == "__main__":
    unittest.main()
