"""Jarvis Wake v1: experimental local log-mel/MLP classifier, never a microphone.

Independent DSP and inference implementation. No pretrained acoustic model,
pickle, dynamic imports from model files, or automatic activation of actions.
"""

import hashlib
import json
import wave
from pathlib import Path

import numpy as np

RATE = 16000
WINDOW = 48000
FEATURES = 40 * 24
SCHEMA = "jarvis-wake-logmel-mlp-v1"
SHAPES = {"mean": (FEATURES,), "scale": (FEATURES,), "w1": (FEATURES, 32),
          "b1": (32,), "w2": (32, 1), "b2": (1,)}


def read_wav(path: Path, *, maximum_seconds=300):
    if path.is_symlink() or path.stat().st_size > RATE * 2 * maximum_seconds + 65536:
        raise ValueError("Áudio excede o limite ou é um link simbólico.")
    with wave.open(str(path), "rb") as source:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, RATE):
            raise ValueError("Use WAV mono PCM16 de 16 kHz.")
        frames = source.getnframes()
        if not 0 < frames <= RATE * maximum_seconds:
            raise ValueError("Duração WAV inválida.")
        raw = source.readframes(frames)
        if len(raw) != frames * 2:
            raise ValueError("WAV truncado.")
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768


def features(audio):
    audio = np.asarray(audio, dtype=np.float32)
    if audio.ndim != 1 or not 0 < len(audio) <= WINDOW or not np.isfinite(audio).all():
        raise ValueError("Janela deve conter entre 1 e 48000 amostras finitas.")
    # Fixed three-second window: do NOT stretch a word into an entire phrase.
    frame_audio = np.pad(audio, (0, WINDOW - len(audio)))
    frames = np.lib.stride_tricks.sliding_window_view(frame_audio, 400)[::160]
    power = np.abs(np.fft.rfft(frames * np.hanning(400), n=512)) ** 2
    mel_min, mel_max = 2595 * np.log10(1 + np.array([60, 7600]) / 700)
    hz = 700 * (10 ** (np.linspace(mel_min, mel_max, 42) / 2595) - 1)
    frequencies = np.linspace(0, RATE / 2, 257)
    filters = np.maximum(0, np.minimum(
        (frequencies[None, :] - hz[:-2, None]) / (hz[1:-1, None] - hz[:-2, None]),
        (hz[2:, None] - frequencies[None, :]) / (hz[2:, None] - hz[1:-1, None]),
    ))
    log_mel = np.log(np.maximum(power @ filters.T, 1e-8))
    # Preserve temporal structure with 24 bins; fixed transform at train/inference.
    pooled = np.stack([part.mean(axis=0) for part in np.array_split(log_mel, 24)])
    return pooled.reshape(-1).astype(np.float32)


def sigmoid(value):
    return 1 / (1 + np.exp(-np.clip(value, -30, 30)))


class WakeModel:
    def __init__(self, parameters, metadata):
        if set(parameters) != set(SHAPES):
            raise ValueError("Parâmetros do modelo incompatíveis.")
        for key, shape in SHAPES.items():
            value = np.asarray(parameters[key], dtype=np.float32)
            if value.shape != shape or not np.isfinite(value).all():
                raise ValueError("Dimensões ou valores do modelo inválidos.")
            parameters[key] = value
        if np.any(parameters["scale"] < .1):
            raise ValueError("Escala do modelo inválida.")
        if not isinstance(metadata, dict) or metadata.get("experimental") is not True:
            raise ValueError("Este motor só aceita modelos explicitamente experimentais.")
        self.parameters = parameters
        self.metadata = metadata

    @classmethod
    def load(cls, path: Path, sha256: str):
        if path.is_symlink() or path.stat().st_size > 4 * 1024 * 1024:
            raise ValueError("Modelo inválido ou muito grande.")
        with path.open("rb") as file:
            raw = file.read(4 * 1024 * 1024 + 1)
        if hashlib.sha256(raw).hexdigest() != sha256:
            raise ValueError("Hash do modelo diferente do esperado.")
        data = json.loads(raw)
        if data.get("schema") != SCHEMA or set(data) != {"schema", "metadata", "parameters"}:
            raise ValueError("Formato do modelo incompatível.")
        return cls(data["parameters"], data["metadata"])

    def scores(self, matrix):
        matrix = np.asarray(matrix, dtype=np.float32)
        if (matrix.ndim != 2 or matrix.shape[1] != FEATURES or len(matrix) > 1000
                or not np.isfinite(matrix).all()):
            raise ValueError("Características inválidas.")
        p = self.parameters
        hidden = np.maximum(0, ((matrix - p["mean"]) / p["scale"]) @ p["w1"] + p["b1"])
        return sigmoid(hidden @ p["w2"] + p["b2"]).reshape(-1)

    def scan(self, audio, threshold=.8):
        if not .5 <= threshold <= .99 or not 0 < len(audio) <= 300 * RATE:
            raise ValueError("Limiar ou duração inválidos.")
        detections, last = [], -10.0
        # Every 250 ms, with a two-second cooldown. Scores are NOT calibrated probabilities.
        for start in range(0, len(audio), RATE // 4):
            chunk = audio[start:start + WINDOW]
            score = float(self.scores(features(chunk)[None, :])[0])
            if score >= threshold and start / RATE - last >= 2:
                last = start / RATE
                detections.append({"window_start_seconds": last, "score": score})
        return detections
