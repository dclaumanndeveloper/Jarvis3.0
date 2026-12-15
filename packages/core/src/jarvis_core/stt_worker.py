"""Bounded, offline STT worker for optional Vosk and faster-whisper engines.

Invoked only in an isolated child process. Never imports optional packages at
core startup, never contacts remote registries, and never falls back silently
to another engine.
"""

from __future__ import annotations

import argparse
import importlib
import json
import struct
import sys
import wave
from array import array
from pathlib import Path

MAX_WAV_BYTES = 25 * 1024 * 1024
MAX_DURATION_S = 300
TARGET_RATE = 16_000
MAX_TEXT_CHARS = 10_000
# The command grammar is pt-BR; letting the model guess the language of a short
# utterance made it hear Spanish.
STT_LANGUAGE = "pt"
# Fixed, non-personal vocabulary hint (never user data) so short commands bias
# towards the words the command grammar actually uses. Keep in sync with
# STT_PROMPT in apps/desktop/src-tauri/src/voice_transcription.rs.
STT_PROMPT = "Jarvis, minhas tarefas, minhas notas, agenda, lembrete, reunião, memória."
STT_BEAM_SIZE = 5
_GENERIC_ERROR = (
    "Motor local de transcrição falhou. Confira o modelo local, o Python "
    "configurado e o WAV (PCM16, até 5 min) em Sistema → Voz; sem fallback automático."
)


def _resample_pcm16(mono: array, source_rate: int) -> bytes:
    if source_rate == TARGET_RATE:
        if sys.byteorder != "little":
            copied = array("h", mono)
            copied.byteswap()
            return copied.tobytes()
        return mono.tobytes()
    total = len(mono)
    out_len = max(1, (total * TARGET_RATE) // source_rate)
    out = array("h")
    if total == 1:
        out.extend([mono[0]] * out_len)
    else:
        scale = (total - 1) / max(1, out_len - 1) if out_len > 1 else 0.0
        for idx in range(out_len):
            pos = idx * scale
            lo = int(pos)
            hi = min(lo + 1, total - 1)
            frac = pos - lo
            sample = round(mono[lo] + (mono[hi] - mono[lo]) * frac)
            out.append(max(-32768, min(32767, sample)))
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def read_pcm16_16k_mono(path: Path) -> bytes:
    """Validate WAV PCM16 mono/stereo (8-96 kHz, <= 5 min, <= 25 MB) and resample."""
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError("WAV deve ser um arquivo existente com caminho absoluto.")
    size = path.stat().st_size
    if size < 44 or size > MAX_WAV_BYTES:
        raise ValueError("WAV inválido ou excede 25 MB.")
    try:
        with wave.open(str(path), "rb") as audio:
            rate = audio.getframerate()
            channels = audio.getnchannels()
            frames = audio.getnframes()
            width = audio.getsampwidth()
            if (
                width != 2
                or channels not in (1, 2)
                or not (8_000 <= rate <= 96_000)
                or not (0 < frames <= rate * MAX_DURATION_S)
            ):
                raise ValueError(
                    "Transcrição requer WAV PCM16, mono ou estéreo, 8 a 96 kHz, até 5 minutos."
                )
            raw = audio.readframes(frames)
    except wave.Error as exc:
        raise ValueError("Arquivo WAV inválido ou não suportado.") from exc
    if len(raw) != frames * channels * 2:
        raise ValueError("WAV truncado.")
    samples = array("h")
    samples.frombytes(raw)
    if sys.byteorder != "little":
        samples.byteswap()
    if channels == 2:
        mono = array(
            "h",
            ((samples[i] + samples[i + 1]) // 2 for i in range(0, len(samples), 2)),
        )
    else:
        mono = samples
    return _resample_pcm16(mono, rate)


def validate_model_dir(path: Path, engine: str) -> Path:
    """Require an existing, non-symlinked local model directory (never a remote ID)."""
    raw = str(path)
    if not raw or len(raw) > 4096 or not path.is_absolute():
        raise ValueError(
            "Informe a pasta local absoluta do modelo (IDs remotos não são aceitos)."
        )
    if path.is_symlink() or not path.is_dir():
        raise ValueError("Pasta de modelo local ausente ou link simbólico não permitido.")
    if engine == "faster_whisper":
        model_bin = path / "model.bin"
        if model_bin.is_symlink() or not model_bin.is_file():
            raise ValueError(
                "Pasta faster-whisper inválida: arquivo local model.bin ausente."
            )
        return path
    if engine == "vosk":
        entries = list(path.iterdir())
        if not entries:
            raise ValueError("Pasta do modelo Vosk está vazia.")
        if any(item.is_symlink() for item in entries):
            raise ValueError("Pasta do modelo Vosk contém link simbólico não permitido.")
        markers = ("am", "conf", "graph", "ivector")
        has_marker = any((path / name).is_dir() for name in markers) or any(
            item.is_file() and item.suffix in {".mdl", ".fst", ".conf"}
            for item in entries
        )
        if not has_marker:
            raise ValueError("Pasta do modelo Vosk não contém estrutura de modelo reconhecida.")
        return path
    raise ValueError("Motor de transcrição inválido.")


def _clean_text(parts: list[str]) -> str:
    text = " ".join(part.strip() for part in parts if isinstance(part, str) and part.strip())
    text = text.strip()
    if not text or len(text) > MAX_TEXT_CHARS:
        raise ValueError("O motor não retornou uma transcrição válida (1 a 10.000 caracteres).")
    return text


def transcribe_vosk(audio: Path, model_dir: Path, *, loader=None) -> str:
    validate_model_dir(model_dir, "vosk")
    pcm = read_pcm16_16k_mono(audio)
    try:
        vosk = loader() if callable(loader) else (loader or importlib.import_module("vosk"))
    except ImportError as exc:
        raise ValueError(
            "Pacote vosk não encontrado no Python configurado. "
            "Instale-o localmente ou escolha outro motor em Sistema → Voz."
        ) from exc
    if hasattr(vosk, "SetLogLevel"):
        vosk.SetLogLevel(-1)
    model = vosk.Model(str(model_dir))
    recognizer = vosk.KaldiRecognizer(model, float(TARGET_RATE))
    if hasattr(recognizer, "SetWords"):
        recognizer.SetWords(False)
    parts: list[str] = []
    chunk_bytes = 8000
    for offset in range(0, len(pcm), chunk_bytes):
        block = pcm[offset : offset + chunk_bytes]
        if recognizer.AcceptWaveform(block):
            chunk_result = json.loads(recognizer.Result())
            parts.append(str(chunk_result.get("text", "")))
    final_result = json.loads(recognizer.FinalResult())
    parts.append(str(final_result.get("text", "")))
    return _clean_text(parts)


def _pcm16_to_float_samples(pcm: bytes):
    samples = array("h")
    samples.frombytes(pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    try:
        import numpy as np

        return np.array(samples, dtype=np.float32) / np.float32(32768.0)
    except ImportError:
        return [value / 32768.0 for value in samples]


def transcribe_faster_whisper(audio: Path, model_dir: Path, *, loader=None) -> str:
    validate_model_dir(model_dir, "faster_whisper")
    pcm = read_pcm16_16k_mono(audio)
    try:
        module = (
            loader()
            if callable(loader)
            else (loader or importlib.import_module("faster_whisper"))
        )
    except ImportError as exc:
        raise ValueError(
            "Pacote faster-whisper não encontrado no Python configurado. "
            "Instale-o localmente ou escolha outro motor em Sistema → Voz."
        ) from exc
    samples = _pcm16_to_float_samples(pcm)
    model = module.WhisperModel(
        str(model_dir),
        device="cpu",
        compute_type="int8",
        cpu_threads=2,
        local_files_only=True,
    )
    if isinstance(samples, list):
        # CTranslate2/faster-whisper expects ndarray when called with an array buffer;
        # pack as float32 via struct only if numpy wasn't present (tests pass custom fake).
        raw_floats = struct.pack(f"<{len(samples)}f", *samples)
        _ = raw_floats
    segments, _ = model.transcribe(
        samples,
        vad_filter=False,
        without_timestamps=True,
        # Auto-detect classified short pt-BR commands as Spanish on a real headset
        # ("Mi estarefas." for "minhas tarefas"), breaking the command grammar.
        language=STT_LANGUAGE,
        beam_size=STT_BEAM_SIZE,
        initial_prompt=STT_PROMPT,
        # Each utterance is independent; carrying text over invites repetition loops.
        condition_on_previous_text=False,
    )
    parts = [getattr(segment, "text", "") for segment in segments]
    return _clean_text(parts)


def run_engine(engine: str, audio: Path, model_dir: Path) -> str:
    if engine == "vosk":
        return transcribe_vosk(audio, model_dir)
    if engine == "faster_whisper":
        return transcribe_faster_whisper(audio, model_dir)
    raise ValueError("Motor de transcrição inválido.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", choices=("vosk", "faster_whisper"), required=True)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        text = run_engine(args.engine, args.audio, args.model)
        print(json.dumps({"text": text}, ensure_ascii=True))
        return 0
    except ValueError as exc:
        print(json.dumps({"error": str(exc)[:240]}, ensure_ascii=True))
        return 1
    except Exception:
        print(json.dumps({"error": _GENERIC_ERROR}, ensure_ascii=True))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
