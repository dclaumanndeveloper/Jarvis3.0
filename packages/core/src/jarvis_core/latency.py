"""How long each kind of action took to run since the program started.

RAM only, bounded, read on request. Only the time an executor took is measured, never what
it was asked to do: the key is the capability and action name, so no text from notes, tasks
or conversations is ever recorded. Nothing here is written to disk.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
from threading import Lock

from .usage_insights import label, safe_key

MAX_SAMPLES = 200  # per kind of action: only the most recent runs count
MAX_KINDS = 64  # distinct kinds of action tracked at once
SHOWN = 12


def percentile(sorted_values, fraction):
    """Nearest-rank percentile of an ascending, non-empty list."""
    index = max(
        0, min(len(sorted_values) - 1, -(-int(fraction * 100) * len(sorted_values) // 100) - 1)
    )
    return sorted_values[index]


class LatencyRecorder:
    def __init__(self, *, maxlen=MAX_SAMPLES, max_kinds=MAX_KINDS):
        self._maxlen, self._max_kinds = maxlen, max_kinds
        self._samples = {}
        self._lock = Lock()
        self.since = datetime.now(timezone.utc)

    def record(self, capability, action, seconds, state):
        if not isinstance(seconds, (int, float)) or seconds < 0 or seconds != seconds:
            return
        key = (str(capability), str(action))
        with self._lock:
            bucket = self._samples.get(key)
            if bucket is None:
                if len(self._samples) >= self._max_kinds:
                    return
                bucket = self._samples[key] = deque(maxlen=self._maxlen)
            bucket.append((float(seconds), str(state)))

    def report(self):
        with self._lock:
            snapshot = {key: list(values) for key, values in self._samples.items()}
        actions = []
        for key, values in snapshot.items():
            times = sorted(seconds for seconds, _ in values)
            states = [state for _, state in values]
            actions.append(
                {
                    "label": label(*key),
                    "key": safe_key(*key),
                    "count": len(times),
                    "mean_ms": round(sum(times) / len(times) * 1000, 1),
                    "p50_ms": round(percentile(times, 0.5) * 1000, 1),
                    "p95_ms": round(percentile(times, 0.95) * 1000, 1),
                    "max_ms": round(times[-1] * 1000, 1),
                    "uncertain": states.count("uncertain"),
                    "failed": states.count("failed"),
                }
            )
        actions.sort(key=lambda item: (-item["p95_ms"], item["key"]))
        return {
            "since": self.since.isoformat(),
            "samples": sum(item["count"] for item in actions),
            "actions": actions[:SHOWN],
            "note": (
                "Tempo que o executor levou desde que o Jarvis abriu (até as últimas "
                f"{self._maxlen} execuções de cada tipo). Fica só na memória, vale para "
                "todos os projetos e some ao fechar o app; mede só a duração, nunca o conteúdo."
            ),
        }
