"""Ferramentas somente leitura de clima e câmbio com APIs públicas (Fase 24.10).

- Clima via Open-Meteo (geocodificação + previsão atual) e câmbio via Frankfurter (BCE),
  com validação estrita via ``validate_public_https_url`` e ``build_pinned_https_opener``.
- Cache em memória com TTL limitado e saída marcada como ``untrusted_content: true``.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from threading import Lock
from typing import Any, Callable
from urllib.parse import urlencode

from .prompt_injection import inspect_untrusted_text
from .secret_scanner import mask_secrets
from .ssrf_guard import SSRFError, build_pinned_https_opener, validate_public_https_url

WEATHER_TTL_SECONDS = 600
FX_TTL_SECONDS = 900
MAX_CACHE_ITEMS = 100
MAX_RESPONSE_BYTES = 64 * 1024
_ISO4217_RE = re.compile(r"^[A-Z]{3}$")

OPEN_METEO_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
FRANKFURTER_LATEST_URL = "https://api.frankfurter.app/latest"


class WeatherFxToolError(ValueError):
    """Erro de validação, SSRF ou consulta externa em clima/câmbio."""


def _default_json_fetcher(url: str, timeout_s: float = 10.0) -> dict[str, Any]:
    validated = validate_public_https_url(url)
    opener = build_pinned_https_opener()
    req = urllib.request.Request(
        validated,
        headers={"User-Agent": "Jarvis-Core/3.0", "Accept": "application/json"},
        method="GET",
    )
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
    except (urllib.error.URLError, SSRFError, TimeoutError, OSError) as exc:
        raise WeatherFxToolError(f"Falha ao consultar API pública: {exc}") from exc
    if len(raw) > MAX_RESPONSE_BYTES:
        raise WeatherFxToolError("Resposta pública excedeu 64 KiB.")
    try:
        parsed = json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise WeatherFxToolError("Resposta JSON inválida da API pública.") from exc
    if not isinstance(parsed, dict):
        raise WeatherFxToolError("Formato inesperado de resposta JSON.")
    return parsed


class WeatherFxToolsService:
    """Serviço somente leitura com cache em memória para clima (Open-Meteo) e câmbio."""

    def __init__(
        self,
        *,
        fetcher: Callable[[str], dict[str, Any]] | None = None,
        mono: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetcher = fetcher or _default_json_fetcher
        self._mono = mono
        self._lock = Lock()
        self._weather_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._fx_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def _get_cached(
        self,
        cache: dict[str, tuple[float, dict[str, Any]]],
        key: str,
    ) -> dict[str, Any] | None:
        with self._lock:
            entry = cache.get(key)
            if entry is None:
                return None
            expires_at, data = entry
            if expires_at <= self._mono():
                cache.pop(key, None)
                return None
            return dict(data, cached=True)

    def _put_cached(
        self,
        cache: dict[str, tuple[float, dict[str, Any]]],
        key: str,
        ttl: int,
        value: dict[str, Any],
    ) -> None:
        with self._lock:
            if len(cache) >= MAX_CACHE_ITEMS:
                oldest = next(iter(cache))
                cache.pop(oldest, None)
            cache[key] = (self._mono() + ttl, dict(value))

    def _fetch_guarded(self, base_url: str, params: dict[str, Any]) -> dict[str, Any]:
        full_url = f"{base_url}?{urlencode(params)}"
        try:
            safe_url = validate_public_https_url(full_url)
        except SSRFError as exc:
            raise WeatherFxToolError(f"URL pública bloqueada pela guarda SSRF: {exc}") from exc
        return self._fetcher(safe_url)

    def get_weather(
        self,
        *,
        city: str | None = None,
        lat: float | None = None,
        lon: float | None = None,
    ) -> dict[str, Any]:
        """Consulta clima atual somente leitura por cidade ou coordenadas geográficas."""
        clean_city = str(city or "").strip()
        resolved_name = clean_city
        if clean_city:
            if len(clean_city) > 100:
                raise WeatherFxToolError("Nome da cidade excede 100 caracteres.")
            cache_key = f"city:{clean_city.casefold()}"
            cached = self._get_cached(self._weather_cache, cache_key)
            if cached is not None:
                return cached
            geo = self._fetch_guarded(
                OPEN_METEO_GEOCODE_URL,
                {"name": clean_city, "count": 1, "language": "pt", "format": "json"},
            )
            results = geo.get("results") or []
            if not results or not isinstance(results[0], dict):
                raise WeatherFxToolError(f"Cidade não encontrada: {clean_city}")
            first = results[0]
            lat_val = float(first["latitude"])
            lon_val = float(first["longitude"])
            resolved_name = str(first.get("name") or clean_city)
        elif lat is not None and lon is not None:
            lat_val = float(lat)
            lon_val = float(lon)
            if not (-90.0 <= lat_val <= 90.0 and -180.0 <= lon_val <= 180.0):
                raise WeatherFxToolError(
                    "Latitude deve estar em [-90, 90] e longitude em [-180, 180]."
                )
            cache_key = f"coord:{lat_val:.3f},{lon_val:.3f}"
            cached = self._get_cached(self._weather_cache, cache_key)
            if cached is not None:
                return cached
            resolved_name = f"{lat_val:.3f},{lon_val:.3f}"
        else:
            raise WeatherFxToolError("Informe 'city' ou par 'lat' e 'lon'.")

        forecast = self._fetch_guarded(
            OPEN_METEO_FORECAST_URL,
            {
                "latitude": round(lat_val, 4),
                "longitude": round(lon_val, 4),
                "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,weather_code",
                "timezone": "auto",
            },
        )
        current = forecast.get("current") or {}
        masked_loc, _ = mask_secrets(resolved_name)
        inj = inspect_untrusted_text(resolved_name, source="weather_city")
        result = {
            "provider": "open-meteo",
            "read_only": True,
            "location": masked_loc[:120],
            "latitude": round(lat_val, 4),
            "longitude": round(lon_val, 4),
            "temperature_c": current.get("temperature_2m"),
            "humidity_pct": current.get("relative_humidity_2m"),
            "wind_kmh": current.get("wind_speed_10m"),
            "weather_code": current.get("weather_code"),
            "cached": False,
            "untrusted_content": True,
            "injection_warnings": list(inj["signals"]),
        }
        self._put_cached(self._weather_cache, cache_key, WEATHER_TTL_SECONDS, result)
        return result

    def get_fx_rate(
        self,
        *,
        base: str,
        target: str,
        amount: float = 1.0,
    ) -> dict[str, Any]:
        """Consulta cotação ISO-4217 pública somente leitura via Frankfurter."""
        base_code = str(base or "").strip().upper()
        target_code = str(target or "").strip().upper()
        if not _ISO4217_RE.fullmatch(base_code) or not _ISO4217_RE.fullmatch(target_code):
            raise WeatherFxToolError("Códigos de moeda devem seguir ISO-4217 (3 letras, ex.: USD).")
        amt = float(amount)
        if amt <= 0 or amt > 1_000_000_000:
            raise WeatherFxToolError("Valor para conversão deve ser positivo e limitado.")
        if base_code == target_code:
            return {
                "provider": "frankfurter",
                "read_only": True,
                "base": base_code,
                "target": target_code,
                "rate": 1.0,
                "amount": amt,
                "converted": round(amt, 4),
                "date": "",
                "cached": False,
                "untrusted_content": True,
            }

        cache_key = f"{base_code}->{target_code}"
        cached = self._get_cached(self._fx_cache, cache_key)
        if cached is not None:
            rate = float(cached["rate"])
            cached["amount"] = amt
            cached["converted"] = round(amt * rate, 4)
            return cached

        payload = self._fetch_guarded(
            FRANKFURTER_LATEST_URL,
            {"from": base_code, "to": target_code},
        )
        rates = payload.get("rates") or {}
        if target_code not in rates:
            raise WeatherFxToolError(f"Cotação indisponível para {base_code} -> {target_code}.")
        rate = float(rates[target_code])
        result = {
            "provider": "frankfurter",
            "read_only": True,
            "base": base_code,
            "target": target_code,
            "rate": rate,
            "amount": amt,
            "converted": round(amt * rate, 4),
            "date": str(payload.get("date") or "")[:20],
            "cached": False,
            "untrusted_content": True,
        }
        self._put_cached(self._fx_cache, cache_key, FX_TTL_SECONDS, result)
        return result


_DEFAULT_SERVICE = WeatherFxToolsService()


def get_weather(
    *,
    city: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
    fetcher: Callable[[str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    svc = _DEFAULT_SERVICE if fetcher is None else WeatherFxToolsService(fetcher=fetcher)
    return svc.get_weather(city=city, lat=lat, lon=lon)


def get_fx_rate(
    *,
    base: str,
    target: str,
    amount: float = 1.0,
    fetcher: Callable[[str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    svc = _DEFAULT_SERVICE if fetcher is None else WeatherFxToolsService(fetcher=fetcher)
    return svc.get_fx_rate(base=base, target=target, amount=amount)
