"""Offline tests for local speaker turn grouping, worker, and Meeting labels."""

import json
import math
import os
import subprocess
import sys
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from jarvis_core import speaker_labeler, speaker_worker
from jarvis_core.backups import LocalBackupService
from jarvis_core.meetings import Meetings
from jarvis_core.receipts import EffectState
from jarvis_core.turns import ActionProposal


def _synth_tone(freq_hz: float, harmonics: tuple[tuple[float, float], ...], duration_s: float):
    rate = 16_000
    n = int(duration_s * rate)
    t = np.arange(n, dtype=np.float64) / rate
    sig = np.zeros(n, dtype=np.float64)
    for mult, amp in harmonics:
        sig += amp * np.sin(2.0 * math.pi * freq_hz * mult * t)
    peak = np.max(np.abs(sig)) or 1.0
    return (0.45 * sig / peak).astype(np.float32)


def _write_pcm16(path: Path, samples: np.ndarray) -> Path:
    pcm = np.clip(samples * 32767.0, -32768.0, 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16_000)
        wav.writeframes(pcm.tobytes())
    return path


class SpeakerLabelerTests(unittest.TestCase):
    def _two_speaker_audio(self) -> np.ndarray:
        silence = np.zeros(int(0.6 * 16_000), dtype=np.float32)
        spk_a1 = _synth_tone(125.0, ((1.0, 1.0), (2.0, 0.5)), 0.9)
        spk_b1 = _synth_tone(290.0, ((1.0, 0.4), (3.0, 0.8), (6.0, 0.7)), 0.9)
        spk_a2 = _synth_tone(128.0, ((1.0, 1.0), (2.0, 0.55)), 0.9)
        return np.concatenate([silence, spk_a1, silence, spk_b1, silence, spk_a2, silence])

    def test_separates_distinct_acoustic_turns_and_preserves_disclaimer(self):
        samples = self._two_speaker_audio()
        turns = speaker_labeler.extract_speech_turns(samples)
        self.assertEqual(len(turns), 3)
        result = speaker_labeler.cluster_turns(turns, samples, max_speakers=4)
        self.assertEqual([seg["speaker"] for seg in result["segments"]], [
            "Locutor 1",
            "Locutor 2",
            "Locutor 1",
        ])
        self.assertEqual(result["speakers"], ["Locutor 1", "Locutor 2"])
        self.assertIn("Não identifica pessoas", result["disclaimer"])
        self.assertIn("biométrica", result["disclaimer"])

    def test_worker_writes_sub_wavs_and_propagates_session_centroids(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            samples = self._two_speaker_audio()
            wav1 = _write_pcm16(root / "part1.wav", samples)
            seg_dir = root / "segs"
            seg_dir.mkdir()
            part1 = speaker_worker.analyze_audio(wav1, max_speakers=4, segments_dir=seg_dir)
            self.assertEqual(len(part1["segments"]), 3)
            for seg in part1["segments"]:
                self.assertTrue((seg_dir / seg["wav_name"]).is_file())

            # Second chunk contains only speaker B (290 Hz profile) + speaker A:
            # propagating centroids keeps speaker B as Locutor 2.
            silence = np.zeros(int(0.6 * 16_000), dtype=np.float32)
            spk_b2 = _synth_tone(295.0, ((1.0, 0.4), (3.0, 0.8), (6.0, 0.7)), 0.9)
            wav2 = _write_pcm16(root / "part2.wav", np.concatenate([silence, spk_b2, silence]))
            part2 = speaker_worker.analyze_audio(
                wav2,
                max_speakers=4,
                initial_centroids=part1["centroids"],
            )
            self.assertEqual(len(part2["segments"]), 1)
            self.assertEqual(part2["segments"][0]["speaker"], "Locutor 2")

    def test_cli_subprocess_inspects_speakers_without_network(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            wav = _write_pcm16(root / "cli.wav", self._two_speaker_audio())
            env = {
                **os.environ,
                "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
            }
            done = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "jarvis_core.speaker_worker",
                    "--audio",
                    str(wav),
                    "--max-speakers",
                    "4",
                ],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            payload = json.loads(done.stdout)
            self.assertEqual(payload["speakers"], ["Locutor 1", "Locutor 2"])

    def test_meetings_speaker_labels_save_relabel_toctou_and_backup_roundtrip(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "project"
            meetings = Meetings(data_dir / "meetings", local_ai=None)
            save_receipt = meetings(
                ActionProposal(
                    "meetings",
                    "save",
                    {
                        "title": "Alinhamento semanal",
                        "transcript": "[Locutor 1] Bom dia.\n[Locutor 2] Prazo amanhã.",
                        "speaker_labels": {"Locutor 1": "Coordenação"},
                    },
                    "Salvar reunião",
                    id="a" * 32,
                )
            )
            self.assertEqual(save_receipt.state, EffectState.CONFIRMED)
            saved = meetings.get("a" * 32)
            self.assertEqual(saved["speaker_labels"], {"Locutor 1": "Coordenação"})

            with self.assertRaises(ValueError):
                meetings.prepare_proposal(
                    "relabel",
                    {"meeting_id": "a" * 32, "speaker_labels": {"Outro": "Pessoa"}},
                )

            summary, params = meetings.prepare_proposal(
                "relabel",
                {
                    "meeting_id": "a" * 32,
                    "speaker_labels": {"Locutor 1": "Coordenação", "Locutor 2": "Operação"},
                },
            )
            self.assertIn("sem reconhecimento biométrico", summary)
            relabel_receipt = meetings(ActionProposal("meetings", "relabel", params, summary))
            self.assertEqual(relabel_receipt.state, EffectState.CONFIRMED)

            # Old transcript_digest fails after speaker_labels changed (TOCTOU guard).
            stale_receipt = meetings(ActionProposal("meetings", "relabel", params, summary))
            self.assertEqual(stale_receipt.state, EffectState.FAILED)

            rendered = meetings.rendered_transcript(meetings.get("a" * 32))
            self.assertIn("[Locutor 1 — Coordenação] Bom dia.", rendered)
            self.assertIn("[Locutor 2 — Operação] Prazo amanhã.", rendered)

            backup_zip = root / "backup.zip"
            LocalBackupService(data_dir).create(backup_zip)
            restored_dir = root / "restored"
            restored_dir.mkdir()
            LocalBackupService(restored_dir).restore(backup_zip)
            restored = Meetings(restored_dir / "meetings", local_ai=None).get("a" * 32)
            self.assertEqual(
                restored["speaker_labels"],
                {"Locutor 1": "Coordenação", "Locutor 2": "Operação"},
            )


if __name__ == "__main__":
    unittest.main()
