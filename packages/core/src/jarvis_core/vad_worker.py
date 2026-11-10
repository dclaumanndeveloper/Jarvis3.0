"""Opt-in, offline Silero ONNX gate. Invoked only in a bounded child process.

Independent NumPy adapter for the upstream input/state/sr contract, not the
Torch-based silero-vad wrapper. Audio is not trimmed or saved by this worker.
"""

import argparse
import hashlib
import json
import math
import wave
from importlib.metadata import version
from pathlib import Path

from .vad_model import MODEL_SHA256, MODEL_SIZE


def verified_model(path: Path) -> bytes:
    if not path.is_absolute() or path.is_symlink() or path.stat().st_size != MODEL_SIZE:
        raise ValueError("Modelo VAD inválido. Baixe o Silero fixado pelo painel.")
    with path.open("rb") as source:
        data = source.read(MODEL_SIZE + 1)
    if hashlib.sha256(data).hexdigest() != MODEL_SHA256:
        raise ValueError("Hash do modelo VAD inválido. Baixe novamente pelo painel.")
    return data


def read_audio(path: Path):
    import numpy as np

    if not path.is_absolute() or path.stat().st_size > 25 * 1024 * 1024:
        raise ValueError("WAV VAD deve ter caminho absoluto e até 25 MB.")
    with wave.open(str(path), "rb") as audio:
        rate, channels, frames = audio.getframerate(), audio.getnchannels(), audio.getnframes()
        if (audio.getsampwidth() != 2 or channels not in (1, 2)
                or rate not in (8000, 16000) or not 0 < frames <= rate * 300):
            raise ValueError("VAD requer WAV PCM16, mono/estéreo, 8 ou 16 kHz, até 5 minutos.")
        raw = audio.readframes(frames)
        if len(raw) != frames * channels * 2:
            raise ValueError("WAV truncado.")
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32).reshape(-1, channels)
    return samples.mean(axis=1) / np.float32(32768), rate


def has_speech(samples, rate: int, session) -> bool:
    """Require three consecutive frames >= .5 (~96 ms), resetting per WAV.

    Carry 64/32 context samples and recurrent state; pad only the last frame.
    This is a gate, NOT upstream get_speech_timestamps or a diarizer.
    """
    import numpy as np

    frame, context_size = (512, 64) if rate == 16000 else (256, 32)
    state = np.zeros((2, 1, 128), dtype=np.float32)
    context = np.zeros((1, context_size), dtype=np.float32)
    consecutive = 0
    for start in range(0, len(samples), frame):
        chunk = samples[start:start + frame]
        chunk = np.pad(chunk, (0, frame - len(chunk))).reshape(1, frame)
        inputs = np.concatenate((context, chunk), axis=1)
        output, state = session.run(None, {
            "input": inputs, "state": state, "sr": np.array(rate, dtype=np.int64),
        })
        if output.shape != (1, 1) or state.shape != (2, 1, 128):
            raise ValueError("Saída VAD incompatível.")
        probability = float(output[0, 0])
        if (not math.isfinite(probability) or not 0 <= probability <= 1
                or not np.isfinite(state).all()):
            raise ValueError("Saída VAD inválida.")
        consecutive = consecutive + 1 if probability >= .5 else 0
        if consecutive >= 3:
            return True
        context = inputs[:, -context_size:]
    return False


def detect(audio: Path, model: Path) -> bool:
    model_data = verified_model(model)
    # No runtime import/session on core startup or before explicit invocation.
    if version("onnxruntime") != "1.31.1":
        raise ValueError("Atualize o ambiente do Jarvis com o extra vad (ONNX Runtime 1.31.1).")
    import onnxruntime as ort

    samples, rate = read_audio(audio)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = False
    session = ort.InferenceSession(
        model_data, sess_options=options, providers=["CPUExecutionProvider"],
    )
    return has_speech(samples, rate, session)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps({"speech": detect(args.audio, args.model)}))
    except Exception:
        # Do not expose file contents, audio, environment or native diagnostics.
        print(json.dumps({"error": (
            "VAD indisponível: confira modelo fixado, extra vad e WAV PCM16 "
            "de 8/16 kHz (até 5 min). Desative o VAD para usar somente Whisper."
        )}))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
