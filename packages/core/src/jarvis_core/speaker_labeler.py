"""Local, opt-in acoustic turn grouping into session labels (Locutor 1, 2...).

Heuristic spectral-envelope clustering in RAM only. Audio is never saved and
no biometric identity claim or enrollment is ever produced.
"""

from __future__ import annotations

import math

import numpy as np

TARGET_RATE = 16_000
MAX_SPEAKERS = 6
DEFAULT_MAX_SPEAKERS = 4
MIN_SPEAKERS = 2
MAX_FINAL_SEGMENTS = 16
DESCRIPTOR_DIM = 12
DISCLAIMER = (
    "Agrupamento acústico local aproximado nesta gravação (Locutor 1, Locutor 2…). "
    "Não identifica pessoas nem confirma identidade biométrica."
)

_BANDS_HZ = (
    (85.0, 170.0),
    (170.0, 300.0),
    (300.0, 520.0),
    (520.0, 880.0),
    (880.0, 1400.0),
    (1400.0, 2200.0),
    (2200.0, 3100.0),
    (3100.0, 4200.0),
)


def extract_speech_turns(
    samples_16k: np.ndarray,
    *,
    min_turn_ms: int = 360,
    pause_split_ms: int = 320,
    max_turns: int = 40,
) -> list[tuple[int, int]]:
    """Detect active speech spans in 16 kHz mono float32 audio."""
    samples = np.asarray(samples_16k, dtype=np.float32).reshape(-1)
    if samples.size < int(0.24 * TARGET_RATE):
        return []
    frame = int(0.03 * TARGET_RATE)  # 480 samples = 30 ms
    hop = frame
    count = samples.size // hop
    if count == 0:
        return []
    trimmed = samples[: count * hop].reshape(count, hop)
    rms = np.sqrt(np.mean(trimmed * trimmed, axis=1) + np.float32(1e-12))
    peak = float(np.max(rms))
    if peak < 0.004:
        return []
    noise_floor = float(np.percentile(rms, 15))
    threshold = max(noise_floor * 2.5, peak * 0.10, 0.004)
    active = rms >= threshold
    if not np.any(active):
        return []

    gap_frames = max(1, round((pause_split_ms / 1000.0) * TARGET_RATE / hop))
    min_frames = max(1, round((min_turn_ms / 1000.0) * TARGET_RATE / hop))

    spans: list[list[int]] = []
    idx = 0
    while idx < count:
        if not active[idx]:
            idx += 1
            continue
        start = idx
        end = idx + 1
        silence = 0
        idx += 1
        while idx < count:
            if active[idx]:
                end = idx + 1
                silence = 0
            else:
                silence += 1
                if silence >= gap_frames:
                    break
            idx += 1
        if end - start >= min_frames:
            spans.append([start, end])

    if not spans:
        on_idx = np.flatnonzero(active)
        s_pos = int(on_idx[0]) * hop
        e_pos = min(samples.size, (int(on_idx[-1]) + 1) * hop)
        if e_pos - s_pos >= int(0.24 * TARGET_RATE):
            return [(s_pos, e_pos)]
        return []

    # Merge closest adjacent spans if over max_turns.
    while len(spans) > max_turns:
        best_i = min(
            range(len(spans) - 1),
            key=lambda i: spans[i + 1][0] - spans[i][1],
        )
        spans[best_i][1] = spans[best_i + 1][1]
        del spans[best_i + 1]

    pad = hop // 2
    turns: list[tuple[int, int]] = []
    for s_f, e_f in spans:
        s_pos = max(0, s_f * hop - pad)
        e_pos = min(samples.size, e_f * hop + pad)
        if turns and s_pos < turns[-1][1]:
            s_pos = turns[-1][1]
        if e_pos > s_pos:
            turns.append((s_pos, e_pos))
    return turns


def acoustic_descriptor(turn_samples: np.ndarray, rate: int = TARGET_RATE) -> list[float]:
    """Compute a zero-centered, L2-normalized 12-float spectral envelope descriptor."""
    audio = np.asarray(turn_samples, dtype=np.float32).reshape(-1)
    if audio.size < 256:
        raise ValueError("Trecho curto demais para agrupamento acústico.")
    win_len = min(1024, max(256, audio.size))
    step = max(128, win_len // 2)
    window = np.hanning(win_len).astype(np.float32)
    freqs = np.fft.rfftfreq(win_len, d=1.0 / float(rate))
    band_masks = [(freqs >= lo) & (freqs < hi) for lo, hi in _BANDS_HZ]
    low_band = (freqs >= 85.0) & (freqs < 280.0)
    mid_band = (freqs >= 280.0) & (freqs < 900.0)

    spectra: list[np.ndarray] = []
    for pos in range(0, max(1, audio.size - win_len + 1), step):
        seg = audio[pos : pos + win_len]
        if seg.size < win_len:
            seg = np.pad(seg, (0, win_len - seg.size))
        if float(np.sqrt(np.mean(seg * seg))) < 0.002:
            continue
        mag = np.abs(np.fft.rfft(seg * window)) + np.float32(1e-7)
        spectra.append(mag * mag)

    if not spectra:
        seg = audio[:win_len]
        if seg.size < win_len:
            seg = np.pad(seg, (0, win_len - seg.size))
        mag = np.abs(np.fft.rfft(seg * window)) + np.float32(1e-7)
        spectra.append(mag * mag)

    avg_pow = np.mean(np.stack(spectra, axis=0), axis=0)
    log_bands = np.array(
        [
            math.log10(float(np.mean(avg_pow[mask])) + 1e-10)
            if np.any(mask)
            else -10.0
            for mask in band_masks
        ],
        dtype=np.float64,
    )
    band_shape = log_bands - float(np.mean(log_bands))

    total_pow = float(np.sum(avg_pow)) + 1e-10
    centroid = float(np.sum(freqs * avg_pow) / total_pow)
    centroid_norm = (centroid - 1100.0) / 900.0

    cumsum = np.cumsum(avg_pow)
    rolloff_idx = int(np.searchsorted(cumsum, 0.85 * cumsum[-1]))
    rolloff_hz = float(freqs[min(rolloff_idx, freqs.size - 1)])
    rolloff_norm = (rolloff_hz - 2000.0) / 1500.0

    zcr = float(np.mean(audio[1:] * audio[:-1] < 0))
    zcr_norm = (zcr - 0.10) / 0.08

    low_val = math.log10(float(np.mean(avg_pow[low_band])) + 1e-10)
    mid_val = math.log10(float(np.mean(avg_pow[mid_band])) + 1e-10)
    tilt = (low_val - mid_val) * 0.75

    vec = np.concatenate(
        [band_shape, np.array([centroid_norm, rolloff_norm, zcr_norm, tilt], dtype=np.float64)]
    )
    norm = float(np.linalg.norm(vec))
    if not math.isfinite(norm) or norm < 1e-9:
        out = [0.0] * DESCRIPTOR_DIM
        out[0] = 1.0
        return out
    unit = vec / norm
    return [round(float(x), 6) for x in unit]


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def _update_centroid(centroid: list[float], sample: list[float], count: int) -> list[float]:
    weight = 1.0 / max(1, count)
    blended = [
        c * (1.0 - weight) + s * weight for c, s in zip(centroid, sample, strict=True)
    ]
    norm = math.sqrt(sum(v * v for v in blended))
    if norm < 1e-9:
        return list(centroid)
    return [round(v / norm, 6) for v in blended]


def _validate_centroids(initial_centroids: list[list[float]] | None) -> list[list[float]]:
    if initial_centroids is None:
        return []
    if not isinstance(initial_centroids, list) or len(initial_centroids) > MAX_SPEAKERS:
        raise ValueError("Centroides iniciais inválidos.")
    cleaned: list[list[float]] = []
    for item in initial_centroids:
        if (
            not isinstance(item, list)
            or len(item) != DESCRIPTOR_DIM
            or any(not isinstance(v, (int, float)) or isinstance(v, bool) for v in item)
        ):
            raise ValueError("Vetor acústico inicial inválido.")
        vals = [float(v) for v in item]
        if any(not math.isfinite(v) for v in vals):
            raise ValueError("Vetor acústico contém valor não finito.")
        norm = math.sqrt(sum(v * v for v in vals))
        if norm < 1e-9:
            raise ValueError("Vetor acústico nulo.")
        cleaned.append([round(v / norm, 6) for v in vals])
    return cleaned


def cluster_turns(
    turns: list[tuple[int, int]],
    samples_16k: np.ndarray,
    *,
    max_speakers: int = DEFAULT_MAX_SPEAKERS,
    initial_centroids: list[list[float]] | None = None,
    similarity_threshold: float = 0.88,
) -> dict:
    """Assign local session labels (Locutor 1..N) to speech turns."""
    if type(max_speakers) is not int or not (MIN_SPEAKERS <= max_speakers <= MAX_SPEAKERS):
        raise ValueError("Máximo de locutores deve ficar entre 2 e 6.")
    centroids = _validate_centroids(initial_centroids)[:max_speakers]
    counts = [1] * len(centroids)
    raw_segments: list[dict] = []

    for start_sample, end_sample in turns:
        if end_sample - start_sample < int(0.24 * TARGET_RATE):
            continue
        desc = acoustic_descriptor(samples_16k[start_sample:end_sample], TARGET_RATE)
        if not centroids:
            centroids.append(desc)
            counts.append(1)
            label_idx = 0
        else:
            sims = [_cosine(desc, c) for c in centroids]
            best_idx = max(range(len(sims)), key=lambda i: sims[i])
            if sims[best_idx] >= similarity_threshold or len(centroids) >= max_speakers:
                label_idx = best_idx
                counts[label_idx] += 1
                centroids[label_idx] = _update_centroid(
                    centroids[label_idx], desc, counts[label_idx]
                )
            else:
                centroids.append(desc)
                counts.append(1)
                label_idx = len(centroids) - 1
        raw_segments.append(
            {
                "speaker": f"Locutor {label_idx + 1}",
                "start_sample": int(start_sample),
                "end_sample": int(end_sample),
                "start_ms": round(start_sample * 1000 / TARGET_RATE),
                "end_ms": round(end_sample * 1000 / TARGET_RATE),
            }
        )

    merged: list[dict] = []
    for seg in raw_segments:
        if (
            merged
            and merged[-1]["speaker"] == seg["speaker"]
            and seg["start_ms"] - merged[-1]["end_ms"] <= 1200
        ):
            merged[-1]["end_sample"] = seg["end_sample"]
            merged[-1]["end_ms"] = seg["end_ms"]
        else:
            merged.append(seg)

    while len(merged) > MAX_FINAL_SEGMENTS:
        merged[-2]["end_sample"] = merged[-1]["end_sample"]
        merged[-2]["end_ms"] = merged[-1]["end_ms"]
        merged.pop()

    speakers: list[str] = []
    for seg in merged:
        if seg["speaker"] not in speakers:
            speakers.append(seg["speaker"])

    return {
        "segments": merged,
        "speakers": speakers,
        "centroids": centroids,
        "disclaimer": DISCLAIMER,
    }
