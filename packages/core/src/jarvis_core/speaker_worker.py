"""Bounded, offline speaker segmentation worker for WAV audio.

Invoked only in an isolated subprocess. Never saves original audio or
acoustic descriptors after completion.
"""

from __future__ import annotations

import argparse
import json
import wave
from pathlib import Path

import numpy as np

from .speaker_labeler import (
    DEFAULT_MAX_SPEAKERS,
    TARGET_RATE,
    cluster_turns,
    extract_speech_turns,
)
from .stt_worker import read_pcm16_16k_mono


def _write_pcm16_wav(path: Path, samples_16k: np.ndarray) -> None:
    clipped = np.clip(samples_16k * np.float32(32767.0), -32768.0, 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(TARGET_RATE)
        wav.writeframes(clipped.tobytes())


def analyze_audio(
    audio: Path,
    *,
    max_speakers: int = DEFAULT_MAX_SPEAKERS,
    initial_centroids: list[list[float]] | None = None,
    segments_dir: Path | None = None,
) -> dict:
    pcm = read_pcm16_16k_mono(audio)
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / np.float32(32768.0)
    turns = extract_speech_turns(samples)
    clustered = cluster_turns(
        turns,
        samples,
        max_speakers=max_speakers,
        initial_centroids=initial_centroids,
    )
    out_segments: list[dict] = []
    if segments_dir is not None:
        if (
            not segments_dir.is_absolute()
            or segments_dir.is_symlink()
            or not segments_dir.is_dir()
        ):
            raise ValueError("Diretório de segmentos inválido.")
    for index, seg in enumerate(clustered["segments"]):
        entry = {
            "speaker": seg["speaker"],
            "start_ms": seg["start_ms"],
            "end_ms": seg["end_ms"],
        }
        if segments_dir is not None:
            name = f"seg_{index:03d}.wav"
            _write_pcm16_wav(
                segments_dir / name,
                samples[seg["start_sample"] : seg["end_sample"]],
            )
            entry["wav_name"] = name
        out_segments.append(entry)

    return {
        "segments": out_segments,
        "speakers": clustered["speakers"],
        "centroids": clustered["centroids"],
        "disclaimer": clustered["disclaimer"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--max-speakers", type=int, default=DEFAULT_MAX_SPEAKERS)
    parser.add_argument("--centroids-file", type=Path, default=None)
    parser.add_argument("--segments-dir", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        initial = None
        if args.centroids_file is not None:
            cf = args.centroids_file
            if (
                not cf.is_absolute()
                or cf.is_symlink()
                or not cf.is_file()
                or cf.stat().st_size > 16_384
            ):
                raise ValueError("Arquivo de centroides inválido.")
            initial = json.loads(cf.read_text(encoding="utf-8"))
        result = analyze_audio(
            args.audio,
            max_speakers=args.max_speakers,
            initial_centroids=initial,
            segments_dir=args.segments_dir,
        )
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except ValueError as exc:
        print(json.dumps({"error": str(exc)[:240]}, ensure_ascii=False))
        return 1
    except Exception:
        print(
            json.dumps(
                {"error": "Falha ao agrupar locutores localmente no WAV."},
                ensure_ascii=False,
            )
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
