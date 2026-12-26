"""Características de filtro Mel (fbank) no formato do Kaldi/WeSpeaker, só com NumPy.

Reproduz `kaldi.fbank` com os parâmetros de inferência do WeSpeaker: 16 kHz, janela de 25 ms a
cada 10 ms (sem preenchimento nas bordas), 80 bandas de 20 Hz a 8 kHz, janela Povey, pré-ênfase
0,97, remoção do nível DC, FFT de 512, energia ao quadrado, logaritmo, sem ruído (dither 0),
amostras na escala de 16 bits (x 32768) e subtração da média no tempo (CMN). Sem rede, sem
arquivo, sem modelo.
"""

import math

SAMPLE_RATE = 16000
FRAME = 400  # 25 ms
SHIFT = 160  # 10 ms
FFT = 512
BINS = 80
LOW_HZ = 20.0
HIGH_HZ = SAMPLE_RATE / 2
PREEMPHASIS = 0.97
EPSILON = 1.1920929e-07  # epsilon do float32, piso do logaritmo como no Kaldi
SCALE = 32768.0


def _mel(hertz):
    return 1127.0 * math.log(1.0 + hertz / 700.0)


def mel_banks():
    """Matriz (BINS, FFT // 2) de pesos triangulares, como o Kaldi (sem o bin de Nyquist)."""
    import numpy as np

    width = SAMPLE_RATE / FFT
    low, high = _mel(LOW_HZ), _mel(HIGH_HZ)
    delta = (high - low) / (BINS + 1)
    mel_of_bin = 1127.0 * np.log(1.0 + width * np.arange(FFT // 2) / 700.0)
    banks = np.zeros((BINS, FFT // 2), dtype=np.float64)
    for index in range(BINS):
        left = low + index * delta
        center = low + (index + 1) * delta
        right = low + (index + 2) * delta
        up = (mel_of_bin - left) / (center - left)
        down = (right - mel_of_bin) / (right - center)
        banks[index] = np.where((mel_of_bin > left) & (mel_of_bin < right), np.minimum(up, down), 0)
    return banks


def povey_window():
    import numpy as np

    return (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(FRAME) / (FRAME - 1))) ** 0.85


def frame_count(samples):
    return 0 if samples < FRAME else 1 + (samples - FRAME) // SHIFT


def fbank(samples):
    """`samples`: float em [-1, 1] a 16 kHz. Devolve (quadros, 80) float32 já com CMN."""
    import numpy as np

    wave = np.asarray(samples, dtype=np.float64) * SCALE
    count = frame_count(len(wave))
    if count < 1:
        raise ValueError("Áudio curto demais para calcular características.")
    index = np.arange(FRAME)[None, :] + SHIFT * np.arange(count)[:, None]
    frames = wave[index]
    frames = frames - frames.mean(axis=1, keepdims=True)
    previous = np.concatenate((frames[:, :1], frames[:, :-1]), axis=1)
    frames = (frames - PREEMPHASIS * previous) * povey_window()
    padded = np.zeros((count, FFT), dtype=np.float64)
    padded[:, :FRAME] = frames
    power = np.abs(np.fft.rfft(padded, axis=1)[:, : FFT // 2]) ** 2
    energies = np.maximum(power @ mel_banks().T, EPSILON)
    features = np.log(energies)
    return (features - features.mean(axis=0, keepdims=True)).astype(np.float32)
