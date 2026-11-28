"""Rate limiting deslizante por capacidade e por origem no core (Fase 17.5).

- Aplica limites por minuto (60 s) e por hora (3.600 s) com configuração persistida em
  ``data_dir/rate-limits.json`` (escopo do perfil, fora do backup de projeto).
- Nunca expande a tabela de autonomia nem autoriza ações sozinho; apenas freia excesso de
  chamadas tanto no portão de autonomia quanto em ``CoreRuntime.confirm_and_execute``.
"""

from __future__ import annotations

import json
import math
import os
import re
import secrets
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

FILE_NAME = "rate-limits.json"
VERSION = 1
MAX_FILE_BYTES = 16_384
MIN_WINDOW_S = 60.0
HOUR_WINDOW_S = 3600.0
MINUTE_RANGE = (1, 60)
HOUR_RANGE = (1, 200)
DEFAULT_PER_MINUTE = 10
DEFAULT_PER_HOUR = 30
MAX_OVERRIDES = 64
ORIGINS = ("user", "external")
_KEY_RE = re.compile(r"[a-z0-9_]+(?:\.[a-z0-9_]+)?")


@dataclass(frozen=True, slots=True)
class RateDecision:
    allowed: bool
    key: str
    origin: str
    blocked_by: str | None
    used_minute: int
    limit_minute: int
    used_hour: int
    limit_hour: int
    retry_after_s: int


def _valid_pair(item: object) -> tuple[int, int] | None:
    if not isinstance(item, dict) or not item or set(item) - {"per_minute", "per_hour"}:
        return None
    pm = item.get("per_minute")
    ph = item.get("per_hour")
    if (
        type(pm) is not int
        or type(ph) is not int
        or not (MINUTE_RANGE[0] <= pm <= MINUTE_RANGE[1])
        or not (HOUR_RANGE[0] <= ph <= HOUR_RANGE[1])
        or ph < pm
    ):
        return None
    return pm, ph


def _default_origins() -> dict[str, dict[str, int]]:
    return {
        "user": {"per_minute": 20, "per_hour": 60},
        "external": {"per_minute": 3, "per_hour": 10},
    }


def _defaults() -> dict:
    return {
        "defaults": {"per_minute": DEFAULT_PER_MINUTE, "per_hour": DEFAULT_PER_HOUR},
        "overrides": {},
        "origins": _default_origins(),
    }


def _parse(raw: object) -> dict | None:
    if not isinstance(raw, dict) or raw.get("version") != VERSION:
        return None
    defaults = _valid_pair(raw.get("defaults"))
    overrides_raw = raw.get("overrides")
    if (
        defaults is None
        or not isinstance(overrides_raw, dict)
        or len(overrides_raw) > MAX_OVERRIDES
    ):
        return None
    overrides: dict[str, dict[str, int]] = {}
    for key, value in overrides_raw.items():
        if not isinstance(key, str) or len(key) > 64 or not _KEY_RE.fullmatch(key):
            return None
        pair = _valid_pair(value)
        if pair is None:
            return None
        overrides[key] = {"per_minute": pair[0], "per_hour": pair[1]}
    origins = _default_origins()
    if "origins" in raw:
        origins_raw = raw["origins"]
        if not isinstance(origins_raw, dict) or set(origins_raw) - set(ORIGINS):
            return None
        for orig_name, value in origins_raw.items():
            pair = _valid_pair(value)
            if pair is None:
                return None
            origins[orig_name] = {"per_minute": pair[0], "per_hour": pair[1]}
    return {
        "defaults": {"per_minute": defaults[0], "per_hour": defaults[1]},
        "overrides": overrides,
        "origins": origins,
    }


class CapabilityRateLimits:
    """Controle de taxa em janelas deslizantes de 1 min e 1 h por capacidade e origem."""

    def __init__(self, data_dir: Path | None, *, clock=time.monotonic) -> None:
        if data_dir is not None and not Path(data_dir).is_absolute():
            raise ValueError("Pasta de limites de taxa deve ser absoluta.")
        self._path = None if data_dir is None else Path(data_dir) / FILE_NAME
        self._clock = clock
        self._lock = Lock()
        self._events: dict[str, deque[float]] = {}
        self.persisted = True
        self._state, self.load_note = self._load()

    def _load(self) -> tuple[dict, str]:
        if self._path is None or not self._path.exists():
            return _defaults(), ""
        try:
            if self._path.is_symlink() or self._path.stat().st_size > MAX_FILE_BYTES:
                raise ValueError
            parsed = _parse(json.loads(self._path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError, RecursionError):
            parsed = None
        if parsed is None:
            return _defaults(), "Arquivo de rate limits inválido; usando padrões seguros."
        return parsed, ""

    def _write(self) -> bool:
        if self._path is None:
            return True
        if self._path.is_symlink():
            return False
        payload = json.dumps(
            {"version": VERSION, **self._state},
            separators=(",", ":"),
            sort_keys=True,
        )
        temporary = self._path.with_name(f".{FILE_NAME}.{secrets.token_hex(6)}.tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with open(temporary, "x", encoding="utf-8") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self._path)
            return True
        except OSError:
            return False
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    @staticmethod
    def _pair_key(capability: str, action: str) -> str:
        return f"{capability}.{action}"

    @staticmethod
    def _origin_key(origin: str) -> str:
        return f"origin:{origin}"

    def _limits_for(self, capability: str, action: str) -> tuple[int, int]:
        overrides = self._state["overrides"]
        exact = overrides.get(self._pair_key(capability, action)) or overrides.get(capability)
        if exact is not None:
            return exact["per_minute"], exact["per_hour"]
        defaults = self._state["defaults"]
        return defaults["per_minute"], defaults["per_hour"]

    def _trim(self, now: float) -> None:
        cutoff = now - HOUR_WINDOW_S
        for key in list(self._events):
            bucket = self._events[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if not bucket:
                del self._events[key]

    def _window_stats(self, key: str, limit_min: int, limit_hour: int, now: float) -> tuple:
        bucket = self._events.get(key, deque())
        min_cutoff = now - MIN_WINDOW_S
        min_events = [ts for ts in bucket if ts > min_cutoff]
        used_min = len(min_events)
        used_hour = len(bucket)
        retry_after = 0
        if used_min >= limit_min and min_events:
            retry_after = max(retry_after, int(math.ceil((min_events[0] + MIN_WINDOW_S) - now)))
        if used_hour >= limit_hour and bucket:
            retry_after = max(retry_after, int(math.ceil((bucket[0] + HOUR_WINDOW_S) - now)))
        allowed = used_min < limit_min and used_hour < limit_hour
        if not allowed and retry_after <= 0:
            retry_after = 1
        return allowed, used_min, used_hour, retry_after

    def _evaluate(self, capability: str, action: str, origin: str, now: float) -> RateDecision:
        if origin not in ORIGINS:
            raise ValueError("Origem de rate limit inválida.")
        self._trim(now)
        key = self._pair_key(capability, action)
        cap_lim_m, cap_lim_h = self._limits_for(capability, action)
        cap_ok, cap_used_m, cap_used_h, cap_retry = self._window_stats(
            key, cap_lim_m, cap_lim_h, now
        )
        orig_cfg = self._state["origins"][origin]
        orig_ok, orig_used_m, orig_used_h, orig_retry = self._window_stats(
            self._origin_key(origin), orig_cfg["per_minute"], orig_cfg["per_hour"], now
        )
        if not cap_ok:
            return RateDecision(
                allowed=False,
                key=key,
                origin=origin,
                blocked_by="capability",
                used_minute=cap_used_m,
                limit_minute=cap_lim_m,
                used_hour=cap_used_h,
                limit_hour=cap_lim_h,
                retry_after_s=cap_retry,
            )
        if not orig_ok:
            return RateDecision(
                allowed=False,
                key=key,
                origin=origin,
                blocked_by="origin",
                used_minute=orig_used_m,
                limit_minute=orig_cfg["per_minute"],
                used_hour=orig_used_h,
                limit_hour=orig_cfg["per_hour"],
                retry_after_s=orig_retry,
            )
        return RateDecision(
            allowed=True,
            key=key,
            origin=origin,
            blocked_by=None,
            used_minute=cap_used_m,
            limit_minute=cap_lim_m,
            used_hour=cap_used_h,
            limit_hour=cap_lim_h,
            retry_after_s=0,
        )

    def check(self, capability: str, action: str, *, origin: str = "user") -> RateDecision:
        with self._lock:
            return self._evaluate(capability, action, origin, self._clock())

    def consume(self, capability: str, action: str, *, origin: str = "user") -> RateDecision:
        with self._lock:
            now = self._clock()
            decision = self._evaluate(capability, action, origin, now)
            if not decision.allowed:
                return decision
            self._events.setdefault(self._pair_key(capability, action), deque()).append(now)
            self._events.setdefault(self._origin_key(origin), deque()).append(now)
            return RateDecision(
                allowed=True,
                key=decision.key,
                origin=origin,
                blocked_by=None,
                used_minute=decision.used_minute + 1,
                limit_minute=decision.limit_minute,
                used_hour=decision.used_hour + 1,
                limit_hour=decision.limit_hour,
                retry_after_s=0,
            )

    def snapshot(self) -> dict:
        with self._lock:
            now = self._clock()
            self._trim(now)
            cap_keys = sorted(
                {k for k in self._events if not k.startswith("origin:")}
                | set(self._state["overrides"])
            )
            usage = []
            for key in cap_keys:
                cap, _, act = key.partition(".")
                cap_lim_m, cap_lim_h = self._limits_for(cap, act or "*")
                ok, um, uh, ra = self._window_stats(key, cap_lim_m, cap_lim_h, now)
                usage.append(
                    {
                        "key": key,
                        "used_minute": um,
                        "limit_minute": cap_lim_m,
                        "used_hour": uh,
                        "limit_hour": cap_lim_h,
                        "limited": not ok,
                        "retry_after_s": ra,
                    }
                )
            return {
                "defaults": dict(self._state["defaults"]),
                "overrides": {k: dict(v) for k, v in self._state["overrides"].items()},
                "origins": {k: dict(v) for k, v in self._state["origins"].items()},
                "ranges": {
                    "per_minute": list(MINUTE_RANGE),
                    "per_hour": list(HOUR_RANGE),
                },
                "persisted": self.persisted,
                "note": self.load_note,
                "usage": usage,
            }

    def update(self, payload: object) -> dict:
        allowed_fields = {"defaults", "overrides", "origins"}
        if not isinstance(payload, dict) or not payload or set(payload) - allowed_fields:
            raise ValueError("Configuração de rate limits inválida.")
        with self._lock:
            next_defaults = dict(self._state["defaults"])
            next_overrides = {k: dict(v) for k, v in self._state["overrides"].items()}
            next_origins = {k: dict(v) for k, v in self._state["origins"].items()}
            if "defaults" in payload:
                raw_def = payload["defaults"]
                candidate = {**next_defaults, **raw_def} if isinstance(raw_def, dict) else None
                pair = _valid_pair(candidate)
                if pair is None:
                    raise ValueError(
                        f"Limites padrão devem ficar em {MINUTE_RANGE[0]}..{MINUTE_RANGE[1]}/min "
                        f"e {HOUR_RANGE[0]}..{HOUR_RANGE[1]}/h (hora >= minuto)."
                    )
                next_defaults = {"per_minute": pair[0], "per_hour": pair[1]}
            if "overrides" in payload:
                overrides_in = payload["overrides"]
                if not isinstance(overrides_in, dict):
                    raise ValueError("Overrides de rate limits inválidos.")
                for key, raw_val in overrides_in.items():
                    if not isinstance(key, str) or len(key) > 64 or not _KEY_RE.fullmatch(key):
                        raise ValueError("Chave de capacidade/ação inválida em rate limits.")
                    if raw_val is None:
                        next_overrides.pop(key, None)
                        continue
                    pair = _valid_pair(raw_val)
                    if pair is None:
                        raise ValueError("Override de rate limit fora dos limites permitidos.")
                    next_overrides[key] = {"per_minute": pair[0], "per_hour": pair[1]}
                if len(next_overrides) > MAX_OVERRIDES:
                    raise ValueError("Quantidade máxima de overrides excedida.")
            if "origins" in payload:
                origins_in = payload["origins"]
                if not isinstance(origins_in, dict) or set(origins_in) - set(ORIGINS):
                    raise ValueError("Limites por origem inválidos.")
                for orig_name, raw_val in origins_in.items():
                    pair = _valid_pair(raw_val)
                    if pair is None:
                        raise ValueError("Limite de origem fora da faixa permitida.")
                    next_origins[orig_name] = {"per_minute": pair[0], "per_hour": pair[1]}
            self._state = {
                "defaults": next_defaults,
                "overrides": next_overrides,
                "origins": next_origins,
            }
            self.persisted = self._write()
        return self.snapshot()
