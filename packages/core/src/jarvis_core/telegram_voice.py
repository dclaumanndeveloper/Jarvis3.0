"""Transcrição local de nota de voz do Telegram. Sem nuvem."""

from __future__ import annotations

from pathlib import Path


def transcribe_local(audio: Path) -> str:
    if not audio.is_file() or audio.is_symlink():
        raise ValueError("Áudio da nota de voz ausente.")
    # Tenta faster-whisper ou vosk se o modelo local já estiver no disco.
    home = Path.home()
    candidates = [
        ("faster_whisper", home / ".jarvis" / "models" / "faster-whisper"),
        ("vosk", home / ".jarvis" / "models" / "vosk"),
    ]
    from .stt_worker import run_engine, validate_model_dir

    last = "Nenhum modelo local de transcrição encontrado."
    for engine, folder in candidates:
        try:
            validate_model_dir(folder, engine)
            text = run_engine(engine, audio, folder)
            if isinstance(text, str) and text.strip():
                return text.strip()[:4000]
        except Exception as exc:
            last = str(exc)[:180]
    raise ValueError(
        "Não foi possível transcrever a nota de voz no aparelho. "
        "Instale um modelo local de voz ou envie o pedido em texto. " + last
    )
