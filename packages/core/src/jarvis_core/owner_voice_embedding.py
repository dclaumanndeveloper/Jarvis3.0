"""Áudio -> vetor de voz do dono. Opt-in, offline, em processo filho limitado.

Só confere e carrega o modelo já baixado (tamanho e SHA-256 fixos), lê um WAV curto, calcula as
características e devolve 256 números. Não grava áudio, não usa rede e não decide nada: o vetor só
alimenta `owner_voice.OwnerVoice`. Com `--delete-input` o WAV temporário é apagado ao fim, inclusive
em erro ou interrupção.
"""

import argparse
import hashlib
import json
import math
import signal
import wave
from importlib.metadata import version
from pathlib import Path

from .owner_voice import DIMENSION, validate_embedding
from .owner_voice_features import SAMPLE_RATE, fbank
from .owner_voice_model import MODEL_SHA256, MODEL_SIZE

MIN_SECONDS = 3
MAX_SECONDS = 15
MAX_BYTES = 1024 * 1024
MIN_RMS = 0.005  # abaixo disso é silêncio ou quase
MAX_CLIPPED = 0.01  # no máximo 1% das amostras no limite do 16 bits
FRIENDLY = (
    "Não foi possível calcular a voz: confira o modelo baixado e um WAV PCM16 mono de 16 kHz."
)


def verified_model(path: Path) -> bytes:
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError("Modelo de voz inválido.")
    if path.stat().st_size != MODEL_SIZE:
        raise ValueError("Modelo de voz inválido.")
    with path.open("rb") as source:
        data = source.read(MODEL_SIZE + 1)
    if len(data) != MODEL_SIZE or hashlib.sha256(data).hexdigest() != MODEL_SHA256:
        raise ValueError("Hash do modelo de voz inválido.")
    return data


def read_audio(path: Path):
    import numpy as np

    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError("WAV inválido.")
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("WAV grande demais.")
    with wave.open(str(path), "rb") as audio:
        rate, channels, frames = audio.getframerate(), audio.getnchannels(), audio.getnframes()
        if audio.getsampwidth() != 2 or channels != 1 or rate != SAMPLE_RATE:
            raise ValueError("Requer WAV PCM16 mono de 16 kHz.")
        if not MIN_SECONDS * rate <= frames <= MAX_SECONDS * rate:
            raise ValueError("A frase deve ter de 3 a 15 segundos.")
        raw = audio.readframes(frames)
    if len(raw) != frames * 2:
        raise ValueError("WAV truncado.")
    pcm = np.frombuffer(raw, dtype="<i2")
    if float((np.abs(pcm.astype(np.int32)) >= 32767).mean()) > MAX_CLIPPED:
        raise ValueError("Áudio estourado.")
    samples = pcm.astype(np.float32) / np.float32(32768)
    if float(np.sqrt(np.mean(samples.astype(np.float64) ** 2))) < MIN_RMS:
        raise ValueError("Áudio quase silencioso.")
    return samples


def embed(samples, session) -> list:
    """Roda o modelo sobre as amostras; `session` é uma InferenceSession (ou um dublê)."""
    import numpy as np

    features = fbank(samples)[None, :, :].astype(np.float32)
    output = session.run(None, {"feats": features})[0]
    if output.shape != (1, DIMENSION) or not np.isfinite(output).all():
        raise ValueError("Saída do modelo incompatível.")
    vector = [float(value) for value in output[0]]
    validate_embedding(vector)
    return vector


def compute(audio: Path, model: Path) -> list:
    model_data = verified_model(model)
    # Nada de onnxruntime na partida do core nem antes de uma chamada explícita.
    if version("onnxruntime") != "1.31.1":
        raise ValueError("Atualize o ambiente do Jarvis (ONNX Runtime 1.31.1).")
    import onnxruntime as ort

    samples = read_audio(audio)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = False
    session = ort.InferenceSession(
        model_data, sess_options=options, providers=["CPUExecutionProvider"]
    )
    return embed(samples, session)


def discard(path: Path) -> None:
    """Apaga o WAV temporário se for um arquivo comum; nunca segue link simbólico."""
    try:
        if path.is_absolute() and path.is_file() and not path.is_symlink():
            path.unlink()
    except OSError:
        pass


def _stop(*_):
    raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--delete-input", action="store_true")
    args = parser.parse_args()
    # Um pedido de parada vira SystemExit, para o `finally` ainda apagar o WAV temporário.
    signal.signal(signal.SIGTERM, _stop)
    try:
        vector = compute(args.audio, args.model)
        if not all(math.isfinite(value) for value in vector):
            raise ValueError("Vetor inválido.")
        print(json.dumps({"embedding": vector}))
    except Exception:
        # Não expõe áudio, caminhos, ambiente nem diagnósticos nativos.
        print(json.dumps({"error": FRIENDLY}))
        raise SystemExit(1) from None
    finally:
        if args.delete_input:
            discard(args.audio)


if __name__ == "__main__":
    main()
