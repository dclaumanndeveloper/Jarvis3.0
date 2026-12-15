"""Offline tests for the Vosk and faster-whisper subprocess STT worker."""

import io
import json
import os
import subprocess
import sys
import unittest
import wave
from array import array
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from jarvis_core import stt_worker


def _write_wav(path: Path, *, rate: int = 16_000, channels: int = 1, frames: int = 800) -> Path:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        samples = array("h", [1000 if i % 2 == 0 else -1000 for i in range(frames * channels)])
        wav.writeframes(samples.tobytes())
    return path


class _FakeVoskModule:
    def __init__(self, final_text="reunião confirmada", chunk_text=""):
        self.log_levels = []
        self.models = []
        self.final_text = final_text
        self.chunk_text = chunk_text
        self.words_flags = []

    def SetLogLevel(self, level):
        self.log_levels.append(level)

    def Model(self, path):
        self.models.append(path)
        return ("model", path)

    def KaldiRecognizer(self, model, rate):
        module = self

        class _Recognizer:
            def __init__(self):
                self.bytes_seen = 0
                self.calls = 0

            def SetWords(self, flag):
                module.words_flags.append(flag)

            def AcceptWaveform(self, data):
                self.bytes_seen += len(data)
                self.calls += 1
                return bool(module.chunk_text) and self.calls == 1

            def Result(self):
                return json.dumps({"text": module.chunk_text})

            def FinalResult(self):
                return json.dumps({"text": module.final_text})

        return _Recognizer()


class _FakeFasterWhisperModule:
    def __init__(self, texts=("anote", "ideia local")):
        self.calls = []
        self.transcribe_kwargs = []
        self.texts = texts

    def WhisperModel(self, model_path, **kwargs):
        self.calls.append((model_path, kwargs))
        parent = self

        class _Segment:
            def __init__(self, text):
                self.text = text

        class _Model:
            def transcribe(self, audio, **tkwargs):
                parent.transcribe_kwargs.append((len(audio), tkwargs))
                return [_Segment(t) for t in parent.texts], {"language": "pt"}

        return _Model()


class SttWorkerTests(unittest.TestCase):
    def test_reads_and_resamples_stereo_48k_wav_to_16k_mono(self):
        with TemporaryDirectory() as tmp:
            wav = _write_wav(Path(tmp) / "stereo.wav", rate=48_000, channels=2, frames=24_000)
            pcm = stt_worker.read_pcm16_16k_mono(wav)
            # 0.5 seconds at 16 kHz mono PCM16 = 8000 * 2 bytes
            self.assertEqual(len(pcm), 16_000)

    def test_rejects_relative_truncated_and_oversized_wavs(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                stt_worker.read_pcm16_16k_mono(Path("relative.wav"))
            wav = _write_wav(root / "trunc.wav", rate=16_000, channels=1, frames=400)
            raw = wav.read_bytes()
            wav.write_bytes(raw[:44])
            with self.assertRaises(ValueError):
                stt_worker.read_pcm16_16k_mono(wav)

    def test_model_dir_validation_blocks_hf_ids_and_missing_model_bin(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                stt_worker.validate_model_dir(
                    Path("Systran/faster-whisper-small"), "faster_whisper"
                )
            empty_fw = root / "fw"
            empty_fw.mkdir()
            with self.assertRaises(ValueError):
                stt_worker.validate_model_dir(empty_fw, "faster_whisper")
            (empty_fw / "model.bin").write_bytes(b"ct2")
            self.assertEqual(stt_worker.validate_model_dir(empty_fw, "faster_whisper"), empty_fw)

            bad_vosk = root / "vosk-empty"
            bad_vosk.mkdir()
            with self.assertRaises(ValueError):
                stt_worker.validate_model_dir(bad_vosk, "vosk")
            good_vosk = root / "vosk-pt"
            (good_vosk / "am").mkdir(parents=True)
            self.assertEqual(stt_worker.validate_model_dir(good_vosk, "vosk"), good_vosk)

    def test_transcribe_vosk_with_fake_module_and_missing_package(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            wav = _write_wav(root / "ok.wav", rate=16_000, channels=1, frames=16_000)
            model_dir = root / "vosk-pt"
            (model_dir / "conf").mkdir(parents=True)
            fake = _FakeVoskModule(chunk_text="olá", final_text="jarvis")
            text = stt_worker.transcribe_vosk(wav, model_dir, loader=lambda: fake)
            self.assertEqual(text, "olá jarvis")
            self.assertEqual(fake.log_levels, [-1])
            self.assertEqual(fake.words_flags, [False])

            def _missing():
                raise ImportError("no vosk")

            with self.assertRaises(ValueError) as ctx:
                stt_worker.transcribe_vosk(wav, model_dir, loader=_missing)
            self.assertIn("Pacote vosk", str(ctx.exception))

            empty_fake = _FakeVoskModule(chunk_text="", final_text="   ")
            with self.assertRaises(ValueError):
                stt_worker.transcribe_vosk(wav, model_dir, loader=lambda: empty_fake)

    def test_transcribe_faster_whisper_forces_local_files_only_offline(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            wav = _write_wav(root / "ok.wav", rate=16_000, channels=1, frames=8_000)
            model_dir = root / "fw-pt"
            model_dir.mkdir()
            (model_dir / "model.bin").write_bytes(b"weights")
            fake = _FakeFasterWhisperModule(texts=("anote", "entrega seis"))
            text = stt_worker.transcribe_faster_whisper(wav, model_dir, loader=lambda: fake)
            self.assertEqual(text, "anote entrega seis")
            self.assertEqual(len(fake.calls), 1)
            self.assertEqual(fake.calls[0][0], str(model_dir))
            self.assertTrue(fake.calls[0][1]["local_files_only"])
            self.assertEqual(fake.calls[0][1]["device"], "cpu")
            self.assertFalse(fake.transcribe_kwargs[0][1]["vad_filter"])
            self.assertEqual(fake.transcribe_kwargs[0][1]["language"], "pt")
            self.assertEqual(fake.transcribe_kwargs[0][1]["beam_size"], stt_worker.STT_BEAM_SIZE)
            self.assertEqual(fake.transcribe_kwargs[0][1]["initial_prompt"], stt_worker.STT_PROMPT)
            self.assertFalse(fake.transcribe_kwargs[0][1]["condition_on_previous_text"])

            def _missing():
                raise ImportError("no faster_whisper")

            with self.assertRaises(ValueError) as ctx:
                stt_worker.transcribe_faster_whisper(wav, model_dir, loader=_missing)
            self.assertIn("faster-whisper", str(ctx.exception))

    def test_cli_subprocess_reports_safe_json_error_when_package_missing(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            wav = _write_wav(root / "cli.wav")
            model_dir = root / "fw-pt"
            model_dir.mkdir()
            (model_dir / "model.bin").write_bytes(b"weights")
            env = {
                **os.environ,
                "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
                "PYTHONIOENCODING": "utf-8",
            }
            done = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "jarvis_core.stt_worker",
                    "--engine",
                    "faster_whisper",
                    "--audio",
                    str(wav),
                    "--model",
                    str(model_dir),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
            )
            self.assertEqual(done.returncode, 1)
            payload = json.loads(done.stdout)
            self.assertIn("error", payload)

    def test_cli_json_survives_windows_stdout_encoding(self):
        args = ["--engine", "faster_whisper", "--audio", "audio.wav", "--model", "model"]
        for result, expected_code, field in (
            ("Olá, amanhã às três — ✓", 0, "text"),
            (ValueError("Transcrição inválida — ✓"), 1, "error"),
        ):
            raw = io.BytesIO()
            output = io.TextIOWrapper(raw, encoding="cp1252", write_through=True)
            with patch.object(stt_worker, "run_engine", side_effect=result if isinstance(result, Exception) else None, return_value=result), patch.object(sys, "stdout", output):
                self.assertEqual(stt_worker.main(args), expected_code)
            payload = json.loads(raw.getvalue().decode("utf-8"))
            self.assertEqual(payload[field], str(result))


if __name__ == "__main__":
    unittest.main()
