"""Áudio sintético e modelo de mentira; sem microfone, rede ou voz real.

Dois testes opcionais só rodam se houver material local: a comparação com `kaldi_native_fbank`
(pacote de referência, não faz parte do projeto) e o modelo real, apontado por
`JARVIS_OWNER_VOICE_MODEL` (arquivo já baixado e conferido).
"""

import hashlib
import io
import json
import os
import subprocess
import sys
import textwrap
import unittest
import wave
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import numpy as np
from jarvis_core import owner_voice_embedding as emb
from jarvis_core import owner_voice_features as feat
from jarvis_core import owner_voice_model
from jarvis_core.owner_voice import DIMENSION, OwnerVoiceError
from regression_helpers import OfflineCase


def tone(seconds=4.0, amplitude=0.3, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(int(16000 * seconds)) / 16000
    wave_ = amplitude * np.sin(2 * np.pi * 220 * t) + 0.05 * rng.standard_normal(len(t))
    return wave_.astype(np.float32)


def write_wav(path, samples, rate=16000, channels=1):
    pcm = np.clip(np.asarray(samples) * 32768, -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm.tobytes())
    return path


class FakeSession:
    def __init__(self, shape=(1, DIMENSION), value=0.1):
        self.shape, self.value, self.calls = shape, value, []

    def run(self, names, inputs):
        self.calls.append(inputs)
        return [np.full(self.shape, self.value, dtype=np.float32)]


class FeatureTests(unittest.TestCase):
    def test_shape_dtype_and_zero_mean(self):
        samples = tone(3.0)
        features = feat.fbank(samples)
        self.assertEqual(features.shape, (1 + (len(samples) - 400) // 160, 80))
        self.assertEqual(features.dtype, np.float32)
        self.assertTrue(np.isfinite(features).all())
        np.testing.assert_allclose(features.mean(axis=0), 0, atol=1e-4)

    def test_deterministic_and_input_untouched(self):
        samples = tone(3.0)
        original = samples.copy()
        np.testing.assert_array_equal(feat.fbank(samples), feat.fbank(samples))
        np.testing.assert_array_equal(samples, original)

    def test_too_short_is_refused(self):
        with self.assertRaises(ValueError):
            feat.fbank(np.zeros(399, dtype=np.float32))

    def test_mel_banks_are_triangles_over_the_kaldi_range(self):
        banks = feat.mel_banks()
        self.assertEqual(banks.shape, (80, 256))
        self.assertTrue((banks >= 0).all() and (banks <= 1).all())
        self.assertTrue((banks.sum(axis=1) > 0).all())
        self.assertEqual(float(banks[:, 0].sum()), 0.0)  # abaixo de 20 Hz nada passa

    def test_povey_window_is_symmetric_and_closed_at_the_edges(self):
        window = feat.povey_window()
        self.assertEqual(len(window), 400)
        np.testing.assert_allclose(window, window[::-1], atol=1e-12)
        self.assertAlmostEqual(float(window[0]), 0.0)

    @unittest.skipUnless(
        __import__("importlib").util.find_spec("kaldi_native_fbank"),
        "pacote de referência kaldi_native_fbank ausente",
    )
    def test_matches_the_kaldi_reference_implementation(self):
        import kaldi_native_fbank as knf

        for samples in (tone(4.0), tone(3.0 + 77 / 16000, 0.1, seed=3)):
            options = knf.FbankOptions()
            options.frame_opts.dither = 0
            options.frame_opts.snip_edges = True
            options.frame_opts.samp_freq = 16000
            options.mel_opts.num_bins = 80
            reference = knf.OnlineFbank(options)
            reference.accept_waveform(16000, (samples * 32768).tolist())
            reference.input_finished()
            expected = np.stack([reference.get_frame(i) for i in range(reference.num_frames_ready)])
            expected = expected - expected.mean(axis=0, keepdims=True)
            mine = feat.fbank(samples)
            self.assertEqual(mine.shape, expected.shape)
            self.assertLess(float(np.abs(mine - expected).max()), 2e-3)


class AudioTests(OfflineCase):
    def test_valid_wav_is_read(self):
        path = write_wav(self.root / "ok.wav", tone(4.0))
        samples = emb.read_audio(path)
        self.assertEqual(samples.dtype, np.float32)
        self.assertEqual(len(samples), 64000)

    def test_rejected_inputs(self):
        cases = {
            "estéreo": write_wav(self.root / "a.wav", np.tile(tone(4.0), 2), channels=2),
            "8 kHz": write_wav(self.root / "b.wav", tone(4.0), rate=8000),
            "curto": write_wav(self.root / "c.wav", tone(2.0)),
            "longo": write_wav(self.root / "d.wav", tone(16.0)),
            "silêncio": write_wav(self.root / "e.wav", np.zeros(64000)),
            "estourado": write_wav(self.root / "f.wav", np.sign(tone(4.0)) * 2),
        }
        for name, path in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                emb.read_audio(path)

    def test_relative_symlink_missing_and_huge_are_refused(self):
        real = write_wav(self.root / "real.wav", tone(4.0))
        link = self.root / "link.wav"
        link.symlink_to(real)
        huge = self.root / "huge.wav"
        huge.write_bytes(b"0" * (emb.MAX_BYTES + 1))
        for path in (Path("relative.wav"), link, self.root / "none.wav", huge):
            with self.subTest(str(path.name)), self.assertRaises(ValueError):
                emb.read_audio(path)

    def test_truncated_wav_is_refused(self):
        path = write_wav(self.root / "t.wav", tone(4.0))
        path.write_bytes(path.read_bytes()[:-1000])
        with self.assertRaises((ValueError, EOFError)):
            emb.read_audio(path)


class EmbedTests(OfflineCase):
    def test_feeds_the_model_the_documented_input_and_returns_a_valid_vector(self):
        session = FakeSession()
        vector = emb.embed(tone(3.0), session)
        self.assertEqual(len(vector), DIMENSION)
        [call] = session.calls
        self.assertEqual(list(call), ["feats"])
        self.assertEqual(call["feats"].dtype, np.float32)
        self.assertEqual(call["feats"].shape[0], 1)
        self.assertEqual(call["feats"].shape[2], 80)

    def test_incompatible_or_invalid_output_is_refused(self):
        for session in (
            FakeSession(shape=(1, 128)),
            FakeSession(shape=(2, DIMENSION)),
            FakeSession(value=float("nan")),
        ):
            with self.assertRaises(ValueError):
                emb.embed(tone(3.0), session)
        with self.assertRaises(OwnerVoiceError):
            emb.embed(tone(3.0), FakeSession(value=0.0))

    def test_model_must_have_the_pinned_size_and_hash(self):
        wrong_size = self.root / "a.onnx"
        wrong_size.write_bytes(b"x")
        same_size = self.root / "b.onnx"
        same_size.write_bytes(b"x" * owner_voice_model.MODEL_SIZE)
        link = self.root / "c.onnx"
        link.symlink_to(same_size)
        for path in (wrong_size, same_size, link, Path("rel.onnx"), self.root / "none.onnx"):
            with self.subTest(path.name), self.assertRaises(ValueError):
                emb.verified_model(path)
        self.assertNotEqual(
            hashlib.sha256(b"x" * owner_voice_model.MODEL_SIZE).hexdigest(),
            owner_voice_model.MODEL_SHA256,
        )


class CommandTests(OfflineCase):
    def run_main(self, wav, *flags):
        output = io.StringIO()
        argv = ["x", "--audio", str(wav), "--model", str(self.root / "m.onnx"), *flags]
        with patch.object(sys, "argv", argv), redirect_stdout(output):
            try:
                emb.main()
                code = 0
            except SystemExit as stop:
                code = stop.code
        return code, json.loads(output.getvalue())

    def test_success_prints_the_vector_and_deletes_the_wav_when_asked(self):
        wav = write_wav(self.root / "s.wav", tone(4.0))
        with patch.object(emb, "compute", return_value=[0.1] * DIMENSION):
            code, result = self.run_main(wav, "--delete-input")
        self.assertEqual(code, 0)
        self.assertEqual(len(result["embedding"]), DIMENSION)
        self.assertFalse(wav.exists())

    def test_failure_deletes_the_wav_and_leaks_no_details(self):
        wav = write_wav(self.root / "f.wav", tone(4.0))
        with patch.object(emb, "compute", side_effect=RuntimeError("segredo /home/x")):
            code, result = self.run_main(wav, "--delete-input")
        self.assertEqual(code, 1)
        self.assertEqual(result, {"error": emb.FRIENDLY})
        self.assertFalse(wav.exists())

    def test_wav_is_kept_without_the_flag(self):
        wav = write_wav(self.root / "k.wav", tone(4.0))
        with patch.object(emb, "compute", return_value=[0.1] * DIMENSION):
            self.run_main(wav)
        self.assertTrue(wav.exists())

    def test_discard_never_follows_a_symlink(self):
        real = write_wav(self.root / "real.wav", tone(4.0))
        link = self.root / "link.wav"
        link.symlink_to(real)
        emb.discard(link)
        self.assertTrue(real.exists())
        emb.discard(Path("relative.wav"))

    @unittest.skipIf(sys.platform == "win32", "SIGTERM só existe no POSIX")
    def test_a_stop_request_still_deletes_the_wav(self):
        wav = write_wav(self.root / "p.wav", tone(4.0))
        ready = self.root / "ready"
        script = textwrap.dedent(
            f"""
            import sys, time
            sys.path.insert(0, {str(Path(__file__).parents[1] / "src")!r})
            from pathlib import Path
            from jarvis_core import owner_voice_embedding as emb
            def slow(*_):
                Path({str(ready)!r}).write_text("1")
                time.sleep(30)
            emb.compute = slow
            sys.argv = ["x", "--audio", {str(wav)!r}, "--model", "/nada", "--delete-input"]
            emb.main()
            """
        )
        child = subprocess.Popen(
            [sys.executable, "-I", "-c", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(child.kill)
        for _ in range(100):
            if ready.exists():
                break
            child.poll()
            __import__("time").sleep(0.1)
        self.assertTrue(ready.exists())
        child.terminate()
        child.wait(10)
        self.assertFalse(wav.exists())


@unittest.skipUnless(os.environ.get("JARVIS_OWNER_VOICE_MODEL"), "modelo real não informado")
class RealModelTests(unittest.TestCase):
    def test_real_model_contract_with_synthetic_audio(self):
        import onnxruntime as ort

        data = emb.verified_model(Path(os.environ["JARVIS_OWNER_VOICE_MODEL"]))
        session = ort.InferenceSession(data, providers=["CPUExecutionProvider"])
        first, again = emb.embed(tone(4.0), session), emb.embed(tone(4.0), session)
        other = emb.embed(tone(4.0, amplitude=0.1, seed=9) * np.linspace(1, 0.2, 64000), session)
        self.assertEqual(first, again)
        self.assertEqual(len(first), DIMENSION)
        self.assertNotEqual(first, other)


if __name__ == "__main__":
    unittest.main()
