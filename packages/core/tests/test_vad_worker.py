"""Synthetic samples and fake inference only; no model/network/microphone."""

import hashlib
import json
import os
import subprocess
import sys
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from jarvis_core import vad_worker, voice_download


class FakeSession:
    def __init__(self, probabilities):
        self.probabilities = iter(probabilities)
        self.calls = []

    def run(self, _, inputs):
        self.calls.append({key: value.copy() for key, value in inputs.items()})
        return (np.array([[next(self.probabilities)]], dtype=np.float32),
                inputs["state"] + 1)


class VadTests(unittest.TestCase):
    def test_silence_and_isolated_spikes_are_not_speech(self):
        session = FakeSession([0, .9, .8, .1, .9, .9, .1])
        self.assertFalse(vad_worker.has_speech(np.zeros(7 * 512), 16000, session))

    def test_three_frames_detect_speech_and_stop_early(self):
        session = FakeSession([.5, .8, .9])
        self.assertTrue(vad_worker.has_speech(np.zeros(100 * 512), 16000, session))
        self.assertEqual(len(session.calls), 3)

    def test_context_recurrence_dtype_and_original_audio_preserved(self):
        audio = np.arange(1025, dtype=np.float32) / 32768
        original = audio.copy()
        session = FakeSession([0, 0, 0])
        self.assertFalse(vad_worker.has_speech(audio, 16000, session))
        first, second, last = session.calls
        np.testing.assert_array_equal(first["input"][0, :64], np.zeros(64))
        np.testing.assert_array_equal(second["input"][0, :64], audio[448:512])
        self.assertEqual(first["input"].shape, (1, 576))
        self.assertEqual(first["input"].dtype, np.float32)
        self.assertEqual(first["sr"].dtype, np.int64)
        self.assertEqual(int(first["sr"]), 16000)
        np.testing.assert_array_equal(first["state"], np.zeros((2, 1, 128)))
        np.testing.assert_array_equal(second["state"], np.ones((2, 1, 128)))
        self.assertEqual(np.count_nonzero(last["input"][0, 65:]), 0)
        np.testing.assert_array_equal(audio, original)

    def test_8khz_contract_and_state_reset_between_files(self):
        for _ in range(2):
            session = FakeSession([0, 0, 0])
            vad_worker.has_speech(np.zeros(768, dtype=np.float32), 8000, session)
            self.assertEqual(session.calls[0]["input"].shape, (1, 288))
            self.assertEqual(int(session.calls[0]["sr"]), 8000)
            self.assertFalse(session.calls[0]["state"].any())

    def test_non_finite_or_out_of_range_probability_rejected(self):
        for value in (float("nan"), float("inf"), -1, 2):
            with self.subTest(value=value), self.assertRaises(ValueError):
                vad_worker.has_speech(np.zeros(512), 16000, FakeSession([value]))

    def test_incompatible_state_and_nonfinite_state_rejected(self):
        for state in (np.zeros((1, 128)), np.full((2, 1, 128), np.nan)):
            class InvalidSession:
                def run(self, *_, state=state):
                    return np.zeros((1, 1)), state
            with self.assertRaises(ValueError):
                vad_worker.has_speech(np.zeros(512), 16000, InvalidSession())

    def test_model_hash_checked_before_runtime_import(self):
        with TemporaryDirectory() as temporary:
            model = Path(temporary) / "model.onnx"
            model.write_bytes(b"not a model")
            with patch.object(vad_worker, "version", side_effect=AssertionError("runtime")):
                with self.assertRaises(ValueError):
                    vad_worker.detect(Path(temporary) / "audio.wav", model)

    def test_model_bytes_are_verified_without_executing_model(self):
        with TemporaryDirectory() as temporary:
            model = Path(temporary) / "fixture"
            model.write_bytes(b"fixture")
            with patch.object(vad_worker, "MODEL_SIZE", 7), patch.object(
                vad_worker, "MODEL_SHA256", hashlib.sha256(b"fixture").hexdigest(),
            ):
                self.assertEqual(vad_worker.verified_model(model), b"fixture")
                model.write_bytes(b"changed")
                with self.assertRaises(ValueError):
                    vad_worker.verified_model(model)

    def write_audio(self, path, rate=16000, channels=1, frames=1600):
        with wave.open(str(path), "wb") as audio:
            audio.setnchannels(channels)
            audio.setsampwidth(2)
            audio.setframerate(rate)
            audio.writeframes(b"\x00\x00" * frames * channels)

    def test_pcm16_mono_stereo_and_supported_rates(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "audio.wav"
            for rate in (8000, 16000):
                for channels in (1, 2):
                    self.write_audio(path, rate, channels)
                    samples, actual_rate = vad_worker.read_audio(path)
                    self.assertEqual(actual_rate, rate)
                    self.assertEqual(samples.shape, (1600,))
                    self.assertEqual(samples.dtype, np.float32)
                    self.assertFalse(samples.any())

    def test_unsupported_rate_channels_empty_and_truncated_rejected(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "audio.wav"
            for rate, channels, frames in ((44100, 1, 10), (16000, 3, 10), (16000, 1, 0)):
                self.write_audio(path, rate, channels, frames)
                with self.assertRaises(ValueError):
                    vad_worker.read_audio(path)
            self.write_audio(path)
            path.write_bytes(path.read_bytes()[:-2])
            with self.assertRaises(ValueError):
                vad_worker.read_audio(path)

    def test_missing_optional_runtime_is_explicit_not_silent_fallback(self):
        with patch.object(vad_worker, "verified_model", return_value=b"fake"), patch.object(
            vad_worker, "version", return_value="old",
        ):
            with self.assertRaisesRegex(ValueError, "1.31.1"):
                vad_worker.detect(Path("audio"), Path("model"))

    def test_child_failure_reports_bounded_diagnostic_not_private_path(self):
        result = subprocess.run(
            [sys.executable, "-m", "jarvis_core.vad_worker", "--audio", "/private/audio",
             "--model", "/private/model"], capture_output=True, timeout=10,
            env={**os.environ, "PYTHONPATH": str(Path(__file__).parents[1] / "src")},
        )
        self.assertNotEqual(result.returncode, 0)
        diagnostic = json.loads(result.stdout)["error"]
        self.assertIn("VAD indisponível", diagnostic)
        self.assertNotIn("private", diagnostic)
        self.assertLess(len(result.stdout), 500)

    def test_old_whisper_download_is_refused_without_network(self):
        with TemporaryDirectory() as temporary, patch.object(
            voice_download, "download", side_effect=AssertionError("network"),
        ):
            with self.assertRaisesRegex(ValueError, "1.9.5"):
                voice_download.install("whisper", Path(temporary))
        self.assertNotIn("whisper", voice_download.CATALOG)

    def test_vad_download_hash_catalog_and_tampered_cache(self):
        url, digest, name = voice_download.CATALOG["vad_model"][0]
        self.assertEqual(digest, vad_worker.MODEL_SHA256)
        self.assertIn("5cd7945676eb32225748052e2e6a0580e4686a08", url)
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "vad_model-pinned-v1"
            target.mkdir()
            (target / name).write_bytes(b"tampered")
            with patch.object(voice_download, "download", side_effect=AssertionError("network")):
                with self.assertRaisesRegex(ValueError, "alterado"):
                    voice_download.install("vad_model", root)


if __name__ == "__main__":
    unittest.main()
