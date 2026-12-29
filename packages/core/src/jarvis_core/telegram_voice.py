"""Transcrição local de nota de voz do Telegram. Sem nuvem."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

MAX_VOICE_BYTES = 2_000_000


def transcribe_local(audio: Path, data_dir: Path | None = None) -> str:
    if not audio.is_file() or audio.is_symlink():
        raise ValueError("Áudio da nota de voz ausente.")
    if audio.stat().st_size > MAX_VOICE_BYTES:
        raise ValueError("Nota de voz excede o limite.")
    settings = _read_voice_settings(data_dir)
    engine = str(settings.get("stt_engine") or "whisper_cpp").strip() or "whisper_cpp"
    with tempfile.TemporaryDirectory(prefix="jarvis-tg-voice-") as folder:
        wav = _as_wav(audio, Path(folder))
        if engine == "whisper_cpp":
            text = _whisper_cpp(wav, settings)
        elif engine in {"vosk", "faster_whisper"}:
            text = _python_engine(engine, wav, settings)
        else:
            raise ValueError("Motor de transcrição inválido. Escolha em Sistema → Voz.")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("A transcrição local da nota de voz voltou vazia.")
    return text.strip()[:4000]


def _data_dir(explicit: Path | None) -> Path:
    if explicit is not None:
        path = Path(explicit)
        if not path.is_absolute():
            raise ValueError("Pasta de dados da voz deve ser absoluta.")
        return path
    raw = os.environ.get("JARVIS_DATA_DIR", "").strip()
    if raw:
        path = Path(raw)
        if not path.is_absolute():
            raise ValueError("JARVIS_DATA_DIR deve ser absoluto.")
        return path
    return Path.home() / ".jarvis3"


def _read_voice_settings(data_dir: Path | None) -> dict:
    path = _data_dir(data_dir) / "voice-settings.json"
    if path.is_symlink() or not path.is_file():
        raise ValueError(
            "Configure o motor e o modelo de transcrição em Sistema → Voz "
            "antes de enviar nota de voz pelo Telegram."
        )
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError("Preferências de voz inválidas. Revise Sistema → Voz.") from exc
    if not isinstance(raw, dict):
        raise ValueError("Preferências de voz inválidas. Revise Sistema → Voz.")
    return raw


def _as_wav(audio: Path, work: Path) -> Path:
    header = audio.read_bytes()[:12]
    if header[:4] == b"RIFF" and header[8:12] == b"WAVE":
        return audio
    if header[:4] != b"OggS":
        raise ValueError("Nota de voz precisa ser OGG/Opus do Telegram ou WAV PCM16.")
    dest = work / "voice.wav"
    if _decode_with_av(audio, dest) or _decode_with_ffmpeg(audio, dest):
        return dest
    raise ValueError(
        "Não foi possível abrir o OGG/Opus da nota de voz. "
        "Instale o extra de transcrição (PyAV) ou o ffmpeg local."
    )


def _decode_with_av(source: Path, dest: Path) -> bool:
    try:
        import av
    except ImportError:
        return False
    try:
        container = av.open(str(source))
        stream = next((item for item in container.streams if item.type == "audio"), None)
        if stream is None:
            return False
        resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=16000)
        frames = []
        for frame in container.decode(stream):
            converted = resampler.resample(frame)
            if converted is None:
                continue
            items = converted if isinstance(converted, list) else [converted]
            for item in items:
                frames.append(bytes(item.planes[0]))
        flushed = resampler.resample(None)
        if flushed:
            items = flushed if isinstance(flushed, list) else [flushed]
            for item in items:
                frames.append(bytes(item.planes[0]))
        container.close()
        pcm = b"".join(frames)
        if not pcm:
            return False
        with wave.open(str(dest), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(16000)
            out.writeframes(pcm)
        return dest.is_file() and dest.stat().st_size > 44
    except Exception:
        return False


def _decode_with_ffmpeg(source: Path, dest: Path) -> bool:
    binary = "ffmpeg"
    try:
        completed = subprocess.run(
            [
                binary, "-nostdin", "-hide_banner", "-loglevel", "error",
                "-i", str(source), "-ac", "1", "-ar", "16000", "-f", "wav", str(dest),
            ],
            check=False,
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0 and dest.is_file() and dest.stat().st_size > 44


def _whisper_cpp(wav: Path, settings: dict) -> str:
    cli = Path(str(settings.get("whisper_cli") or ""))
    model = Path(str(settings.get("whisper_model") or ""))
    if not cli.is_absolute() or not model.is_absolute() or cli.is_symlink() or model.is_symlink():
        raise ValueError("Configure o executável e o modelo Whisper em Sistema → Voz.")
    if not cli.is_file() or not model.is_file():
        raise ValueError("Executável ou modelo Whisper ausente. Revise Sistema → Voz.")
    try:
        completed = subprocess.run(
            [str(cli), "-m", str(model), "-f", str(wav), "-l", "pt", "-nt"],
            check=False,
            capture_output=True,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("Whisper local falhou ao transcrever a nota de voz.") from exc
    if completed.returncode:
        raise ValueError("Whisper local falhou ao transcrever a nota de voz.")
    return completed.stdout.decode("utf-8", "replace").strip()


def _python_engine(engine: str, wav: Path, settings: dict) -> str:
    from .stt_worker import run_engine, validate_model_dir

    key = "vosk_model" if engine == "vosk" else "faster_whisper_model"
    model = Path(str(settings.get(key) or ""))
    validate_model_dir(model, engine)
    python_key = "vosk_python" if engine == "vosk" else "faster_whisper_python"
    custom = str(settings.get(python_key) or "").strip()
    python = Path(custom) if custom else Path(sys.executable)
    if custom and (not python.is_absolute() or python.is_symlink() or not python.is_file()):
        raise ValueError("Python do motor de voz inválido. Revise Sistema → Voz.")
    if python.resolve() == Path(sys.executable).resolve():
        return run_engine(engine, wav, model)
    try:
        completed = subprocess.run(
            [
                str(python), "-m", "jarvis_core.stt_worker",
                "--engine", engine, "--audio", str(wav), "--model", str(model),
            ],
            check=False,
            capture_output=True,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("Motor local de transcrição falhou.") from exc
    try:
        payload = json.loads(completed.stdout.decode("utf-8", "replace") or "{}")
    except ValueError as exc:
        raise ValueError("Motor local de transcrição falhou.") from exc
    if completed.returncode or not isinstance(payload, dict) or not payload.get("text"):
        raise ValueError(str(payload.get("error") or "Motor local de transcrição falhou.")[:180])
    return str(payload["text"])
