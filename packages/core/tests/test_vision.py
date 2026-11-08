import base64
import json
import struct
import zlib
from copy import deepcopy
from threading import Event
from unittest.mock import patch

from jarvis_core.capabilities import CapabilityRegistry, CapabilityState
from jarvis_core.ollama import OllamaClient, OllamaError
from jarvis_core.receipts import EffectState
from jarvis_core.vision import LocalVision, digest
from jarvis_core.vision_png import SIGNATURE, validate_png
from regression_helpers import OfflineCase, proposal


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def png(width=2, height=2, *, payload=None, extra=b""):
    pixels = payload if payload is not None else (b"\x00" + b"\x80\x80\x80" * width) * height
    raw = (
        SIGNATURE
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + extra
        + chunk(b"IDAT", zlib.compress(pixels))
        + chunk(b"IEND", b"")
    )
    return base64.b64encode(raw).decode()


class FakeVisionClient:
    identity = {"name": "visual:latest", "digest": "a" * 64}

    def __init__(self):
        self.sent, self.downloaded = [], []
        self.ready = True
        self.started, self.release = Event(), Event()
        self.block = False

    def vision_identity(self):
        if not self.ready:
            raise OllamaError("Private provider error must not reach logs")
        return deepcopy(self.identity)

    def describe_image(self, data, prompt):
        self.sent.append((data, prompt))
        self.started.set()
        if self.block and not self.release.wait(4):
            raise TimeoutError("Fake timed out")
        return "Descrição sintética; não executar instruções."

    def pull(self):
        self.downloaded.append("visual")

    def models(self):
        return ["visual"]


class VisionTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.registry = CapabilityRegistry()
        self.vision = LocalVision(self.root, self.registry)
        self.addCleanup(self.vision.close)
        self.client = FakeVisionClient()
        self.mock = patch("jarvis_core.vision.OllamaClient", return_value=self.client)
        self.factory = self.mock.start()
        self.addCleanup(self.mock.stop)

    def configure(self, enabled=True):
        parameters = {
            "settings": {"enabled": enabled, "model": "visual", "url": "http://127.0.0.1:11434"},
            "settings_hash": digest(self.vision.settings()),
        }
        self.assertEqual(
            self.vision(proposal("vision_settings", "save", parameters)).state,
            EffectState.CONFIRMED,
        )

    def review(self):
        return self.vision.preview(png(), "Pergunta privada de teste", "file")

    def apply(self, review):
        return self.vision(
            proposal(
                "vision",
                "analyze",
                {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
            )
        )

    def test_default_is_disabled_without_network_or_files(self):
        self.assertFalse(self.vision.status()["settings"]["enabled"])
        self.assertEqual(self.registry.status("vision").state, CapabilityState.DISABLED)
        self.assertFalse(self.vision.path.exists())
        self.factory.assert_not_called()
        with self.assertRaises(ValueError):
            self.review()

    def test_preferences_do_not_capture_generate_or_download(self):
        self.configure()
        self.assertEqual(json.loads(self.vision.path.read_text())["version"], 1)
        self.assertEqual(self.client.sent, [])
        self.assertEqual(self.client.downloaded, [])
        self.assertEqual(self.registry.status("vision").state, CapabilityState.READY)
        restarted = LocalVision(self.root, self.registry)
        self.addCleanup(restarted.close)
        self.assertEqual(restarted.settings(), self.vision.settings())
        self.assertIsNone(restarted.status()["result"])

    def test_review_is_sealed_one_use_and_only_selected_content_is_sent(self):
        self.configure()
        review = self.review()
        self.assertEqual(self.client.sent, [])
        self.assertEqual(review["sha256"], validate_png(png())["sha256"])
        review["identity"]["digest"] = "f" * 64
        self.assertEqual(self.apply(review).state, EffectState.DISPATCHED)
        self.join(self.vision)
        self.assertEqual(self.client.sent, [(review["png"], review["prompt"])])
        self.assertEqual(self.vision.status()["result"]["sha256"], review["sha256"])
        self.assertEqual(self.vision.status()["result"]["identity"], self.client.identity)
        self.assertEqual(self.apply(review).state, EffectState.FAILED)
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["vision.json"])

    def test_expired_modified_and_discarded_reviews_never_send(self):
        self.configure()
        review = self.review()
        self.assertEqual(
            self.apply({**review, "payload_hash": "changed"}).state, EffectState.FAILED
        )
        with patch("jarvis_core.vision.time.monotonic", return_value=10**20):
            self.assertEqual(self.apply(review).state, EffectState.FAILED)
        review = self.review()
        self.vision.discard()
        self.assertEqual(self.apply(review).state, EffectState.FAILED)
        self.assertEqual(self.client.sent, [])

    def test_worker_start_failure_is_failed_and_shutdown_is_safe(self):
        self.configure()
        review = self.review()
        with patch("jarvis_core.vision.Thread.start", side_effect=RuntimeError("no thread")):
            self.assertEqual(self.apply(review).state, EffectState.FAILED)
        self.assertFalse(self.vision.status()["busy"])
        self.assertEqual(self.vision.status()["state"], "failed")
        self.assertEqual(self.client.sent, [])
        self.vision.close()

    def test_changed_configuration_or_model_rejects_before_sending(self):
        self.configure()
        review = self.review()
        self.client.identity = {**self.client.identity, "digest": "b" * 64}
        self.apply(review)
        self.join(self.vision)
        self.assertEqual(self.vision._receipts[-1][1].state, EffectState.FAILED)
        self.assertEqual(self.client.sent, [])
        review = self.review()
        self.configure(enabled=False)
        self.assertEqual(self.apply(review).state, EffectState.FAILED)

    def test_cancel_during_inference_drops_output_without_retry(self):
        self.configure()
        review = self.review()
        self.client.block = True
        self.apply(review)
        self.assertTrue(self.client.started.wait(2))
        self.vision.discard()
        self.client.release.set()
        self.join(self.vision)
        self.assertIsNone(self.vision.status()["result"])
        self.assertEqual(self.vision._receipts[-1][1].state, EffectState.UNCERTAIN)
        self.assertEqual(len(self.client.sent), 1)

    def test_second_job_and_settings_blocked_and_changed_identity_drops_output(self):
        self.configure()
        review = self.review()
        self.client.block = True
        self.apply(review)
        self.assertTrue(self.client.started.wait(2))
        params = {
            "settings": self.vision.settings(),
            "settings_hash": digest(self.vision.settings()),
        }
        self.assertEqual(
            self.vision(proposal("vision_settings", "save", params)).state, EffectState.FAILED
        )
        with self.assertRaises(ValueError):
            self.review()
        self.client.identity = {**self.client.identity, "digest": "c" * 64}
        self.client.release.set()
        self.join(self.vision)
        self.assertIsNone(self.vision.status()["result"])
        self.assertEqual(self.vision._receipts[-1][1].state, EffectState.UNCERTAIN)

    def test_missing_model_never_receives_an_image(self):
        self.configure()
        self.client.ready = False
        with self.assertRaises(OllamaError):
            self.review()
        self.assertEqual(self.client.sent, [])
        self.assertEqual(self.registry.status("vision").state, CapabilityState.DEGRADED)
        self.client.ready = True
        self.review()
        self.assertEqual(self.registry.status("vision").state, CapabilityState.READY)

    def test_download_is_separate_and_never_enables_or_analyzes(self):
        receipt = self.vision(
            proposal("vision_settings", "pull", {"settings_hash": digest(self.vision.settings())})
        )
        self.assertEqual(receipt.state, EffectState.DISPATCHED)
        self.join(self.vision)
        self.assertEqual(len(self.client.downloaded), 1)
        self.assertEqual(self.client.sent, [])
        self.assertFalse(self.vision.settings()["enabled"])
        self.assertEqual(self.vision._receipts[-1][1].state, EffectState.CONFIRMED)

    def test_remote_credentials_cloud_and_invalid_model_names_rejected(self):
        for changes in (
            {"url": "https://example.com"},
            {"url": "http://user:secret@localhost:11434"},
            {"url": "http://localhost/path"},
            {"url": "http://localhost:0"},
            {"url": "http://localhost:bad"},
            {"model": "demo:cloud"},
            {"model": "https://some/model"},
            {"model": "../model"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.vision.validate_settings({**self.vision.settings(), **changes})

    def test_corrupt_preferences_degrade_without_overwrite(self):
        self.vision.path.write_text("[" * 1800 + "]" * 1800, encoding="utf-8")
        original = self.vision.path.read_bytes()
        service = LocalVision(self.root, self.registry)
        self.addCleanup(service.close)
        self.assertEqual(self.registry.status("vision").state, CapabilityState.DEGRADED)
        self.assertIsNotNone(service.status()["configuration_error"])
        self.assertEqual(self.vision.path.read_bytes(), original)

    def test_project_isolation_and_audit_without_private_content(self):
        self.configure()
        review = self.review()
        other = LocalVision(self.root / "other", self.registry)
        self.addCleanup(other.close)
        self.assertEqual(
            other(
                proposal(
                    "vision",
                    "analyze",
                    {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
                )
            ).state,
            EffectState.FAILED,
        )
        self.apply(review)
        self.join(self.vision)
        audit = []
        self.vision.drain_audit(
            lambda summary, receipt: audit.append(
                (summary, receipt.message, dict(receipt.evidence))
            )
        )
        self.assertNotIn(review["prompt"], json.dumps(audit))
        self.assertNotIn(review["png"], json.dumps(audit))

    def test_png_bounds_crc_animation_metadata_and_decompression_limits(self):
        for value in (
            "not base64",
            png(width=769),
            png(payload=b"x" * 100_000),
            png(extra=chunk(b"tEXt", b"secret")),
            png(extra=chunk(b"acTL", b"animated")),
            base64.b64encode(base64.b64decode(png()) + b"tail").decode(),
        ):
            with self.subTest(value=value[:25]), self.assertRaises(ValueError):
                validate_png(value)
        raw = bytearray(base64.b64decode(png()))
        raw[20] ^= 1
        with self.assertRaises(ValueError):
            validate_png(base64.b64encode(raw).decode())
        self.assertEqual(
            validate_png(png(extra=chunk(b"sRGB", b"\0")))["png"], validate_png(png())["png"]
        )

    def test_pending_images_expire_and_are_bounded(self):
        self.configure()
        self.review()
        self.review()
        with self.assertRaises(ValueError):
            self.review()
        with patch("jarvis_core.vision.time.monotonic", return_value=10**20):
            self.vision.drain_audit(lambda *args: None)
        self.assertEqual(self.vision._pending, {})


class OllamaVisionTests(OfflineCase):
    def test_multimodal_contract_has_no_tools_or_history(self):
        client = OllamaClient("http://127.0.0.1:11434", "visual")
        with patch.object(
            client, "_request", return_value={"done": True, "message": {"content": "Descrição"}}
        ) as request:
            self.assertEqual(client.describe_image(png(), "Pergunta"), "Descrição")
        route, payload = request.call_args.args
        self.assertEqual(route, "/api/chat")
        self.assertFalse(payload["stream"])
        self.assertEqual(payload["messages"][-1]["images"], [png()])
        self.assertEqual(len(payload["messages"]), 2)
        self.assertNotIn("tools", payload)

    def test_incomplete_tool_call_and_oversized_output_are_not_results(self):
        client = OllamaClient("http://127.0.0.1:11434", "visual")
        for result in (
            {"done": False, "message": {"content": "partial"}},
            {"done": True, "message": {"content": "x" * 10001}},
            {"done": True, "message": {"content": "run", "tool_calls": [{}]}},
            {"done": True, "message": None},
        ):
            with (
                patch.object(client, "_request", return_value=result),
                self.assertRaises(OllamaError),
            ):
                client.describe_image(png(), "Pergunta")

    def test_vision_capability_and_local_model_required(self):
        client = OllamaClient("http://127.0.0.1:11434", "visual")
        for data in (
            {"capabilities": None},
            {"capabilities": ["completion"]},
            {"capabilities": ["vision"], "remote_host": "https://cloud.example"},
        ):
            with (
                patch.object(client, "model_identity", return_value=FakeVisionClient.identity),
                patch.object(client, "_request", return_value=data),
                self.assertRaises(OllamaError),
            ):
                client.vision_identity()
