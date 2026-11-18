"""Public observations for the Earth panel ("Olho de Deus"): earthquakes, the ISS and flights.

Every refresh is a reviewed, one-use request. Nothing here polls, runs at startup, persists data or
discovers the computer's location; only coordinates the user typed leave the computer, and only to the
fixed hosts listed in ``SOURCES``. Provider records are untrusted data and never authorize anything.
"""

from __future__ import annotations

import math
import secrets
import time
from copy import deepcopy

from .receipts import EffectState, ExecutionReceipt
from . import geo_runner

MAX_CONTACTS = 500
REVIEW_TTL = 300
STALE_AFTER = 3600
SOURCES = {
    "earthquakes": {
        "name": "USGS",
        "host": "earthquake.usgs.gov",
        "path": "/earthquakes/feed/v1.0/summary/all_day.geojson",
        "sends": "nada além do seu endereço IP e dos metadados da conexão",
        "scope": "terremotos globais nas últimas 24 h",
    },
    "satellites": {
        "name": "Where the ISS at?",
        "host": "api.wheretheiss.at",
        "path": "/v1/satellites/25544",
        "sends": "nada além do seu endereço IP e dos metadados da conexão",
        "scope": "posição e altitude calculadas da ISS",
    },
    "flights": {
        "name": "adsb.lol",
        "host": "api.adsb.lol",
        "path": "/v2/point/{lat}/{lon}/250",
        "sends": "as coordenadas escolhidas, com 5 casas decimais, além do seu endereço IP",
        "scope": "aeronaves ADS-B em 250 milhas náuticas (cerca de 463 km) ao redor das coordenadas",
    },
}
LAYER_ORDER = ("earthquakes", "satellites", "flights")


class GeoError(ValueError):
    """User-facing, safe message."""


def number(value, minimum, maximum):
    """Reject booleans, non-finite values and out-of-range numbers."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Número inválido.")
    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError("Número fora do intervalo.")
    return float(value)


def label(value):
    return "".join(c for c in str(value or "")[:160] if c.isprintable()).strip()


def path_for(layer, latitude, longitude):
    return SOURCES[layer]["path"].format(lat=f"{latitude:.5f}", lon=f"{longitude:.5f}")


def parse_contacts(layer, payload, now):
    """Normalize provider records; a malformed record is omitted, never trusted."""
    if not isinstance(payload, dict):
        raise ValueError("Resposta inválida.")
    if layer == "flights":
        records = payload.get("ac", payload.get("aircraft"))
    elif layer == "earthquakes":
        records = payload.get("features")
    elif layer == "satellites":
        records = [payload] if payload.get("id") == 25544 else None
    else:
        raise ValueError("Camada inválida.")
    if not isinstance(records, list):
        raise ValueError("Catálogo inválido.")
    contacts = []
    for record in records[:10000]:
        try:
            if not isinstance(record, dict):
                continue
            if layer == "flights":
                lat, lon = record["lat"], record["lon"]
                age = number(record["seen_pos"], 0, 86400)
                feed_time = number(payload.get("now", now * 1000), 0, (now + 300) * 1000) / 1000
                observed = feed_time - age
                identity = label(record["hex"])
                name = label(record.get("flight") or identity)
                detail = f"ADS-B · posição há {age:.0f} s"
            elif layer == "earthquakes":
                lon, lat, *_ = record["geometry"]["coordinates"]
                props = record["properties"]
                observed = number(props["time"], 0, (now + 300) * 1000) / 1000
                magnitude = number(props["mag"], -10, 15)
                identity = label(record["id"])
                name = label(props.get("place") or identity)
                detail = f"Magnitude {magnitude:g} · últimas 24 h"
            else:
                lat, lon = record["latitude"], record["longitude"]
                observed = number(record["timestamp"], 0, now + 300)
                altitude = number(record["altitude"], 0, 100000)
                identity, name = "25544", "ISS"
                detail = f"Altitude {altitude:.1f} km · posição calculada"
            lat, lon = number(lat, -90, 90), number(lon, -180, 180)
            if not identity:
                continue
            contacts.append(
                {
                    "id": identity, "layer": layer, "label": name or identity, "lat": lat, "lon": lon,
                    "observed_at": observed, "detail": detail, "source": SOURCES[layer]["name"],
                }
            )
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        if len(contacts) >= MAX_CONTACTS:
            break
    if records and not contacts:
        raise ValueError("Nenhuma observação válida.")
    return contacts


def validate_contacts(layer, contacts, now):
    """The core never trusts the worker's output either: same limits, same fields."""
    if not isinstance(contacts, list) or len(contacts) > MAX_CONTACTS:
        raise ValueError("Contatos inválidos.")
    keys = {"id", "layer", "label", "lat", "lon", "observed_at", "detail", "source"}
    result = []
    for item in contacts:
        if not isinstance(item, dict) or set(item) != keys or item["layer"] != layer:
            raise ValueError("Contato inválido.")
        result.append(
            {
                "id": label(item["id"]),
                "layer": layer,
                "label": label(item["label"]),
                "lat": number(item["lat"], -90, 90),
                "lon": number(item["lon"], -180, 180),
                "observed_at": number(item["observed_at"], 0, now + 300),
                "detail": label(item["detail"]),
                "source": SOURCES[layer]["name"],
            }
        )
    return result


class GeoPanel:
    """Executor for capability ``geo``. No polling, no startup traffic, RAM only."""

    def __init__(self, *, clock=time.monotonic, now=time.time, runner=None):
        self._clock, self._now = clock, now
        self._runner = runner
        self._pending = {}
        self._data = {}
        self._center = None
        self._busy = False

    # --- reading ----------------------------------------------------------------

    def status(self):
        now = self._now()
        layers = {}
        for layer in LAYER_ORDER:
            item = self._data.get(layer)
            if item is None:
                continue
            layers[layer] = {
                **{k: v for k, v in item.items() if k != "contacts"},
                "stale": now - item["fetched_at"] > STALE_AFTER,
                "contacts": deepcopy(item["contacts"]),
            }
        return {
            "sources": {k: {f: v[f] for f in ("name", "host", "sends", "scope")} for k, v in SOURCES.items()},
            "layers": layers,
            "center": self._center,
            "busy": self._busy,
            "max_contacts": MAX_CONTACTS,
        }

    # --- review -----------------------------------------------------------------

    def _expire(self):
        now = self._clock()
        self._pending = {key: item for key, item in self._pending.items() if item["expires"] > now}

    def prepare(self, action, payload):
        if action != "refresh" or not isinstance(payload, dict):
            raise GeoError("Ação inválida.")
        self._expire()
        if len(self._pending) >= 3:
            raise GeoError("Descarte as revisões anteriores antes de preparar outra.")
        layers = payload.get("layers")
        if (
            not isinstance(layers, list)
            or not 1 <= len(layers) <= 3
            or len(set(map(str, layers))) != len(layers)
            or any(layer not in SOURCES for layer in layers)
        ):
            raise GeoError("Escolha de 1 a 3 camadas: terremotos, ISS ou voos.")
        layers = [layer for layer in LAYER_ORDER if layer in layers]
        latitude = longitude = None
        if "flights" in layers:
            try:
                latitude = round(number(payload.get("latitude"), -90, 90), 5)
                longitude = round(number(payload.get("longitude"), -180, 180), 5)
            except ValueError:
                raise GeoError("Informe latitude (-90 a 90) e longitude (-180 a 180) para consultar voos.") from None
        request = {"layers": layers, "latitude": latitude, "longitude": longitude}
        request_id = secrets.token_hex(16)
        signature = geo_runner.digest({"id": request_id, "request": request})
        self._pending[request_id] = {"request": request, "hash": signature, "expires": self._clock() + REVIEW_TTL}
        return {
            "request_id": request_id,
            "payload_hash": signature,
            "expires_in": REVIEW_TTL,
            "preview": {
                "layers": [
                    {
                        "layer": layer,
                        "source": SOURCES[layer]["name"],
                        "host": SOURCES[layer]["host"],
                        "url": "https://" + SOURCES[layer]["host"] + path_for(layer, latitude or 0, longitude or 0)
                        if layer == "flights" else "https://" + SOURCES[layer]["host"] + SOURCES[layer]["path"],
                        "scope": SOURCES[layer]["scope"],
                        "sends": SOURCES[layer]["sends"],
                    }
                    for layer in layers
                ],
                "center": [latitude, longitude] if latitude is not None else None,
                "effect": (
                    "Consulta cada fonte acima, uma vez, por HTTPS, sem redirecionamentos e sem cookies. Cada provedor "
                    "vê o seu endereço IP e o horário da consulta"
                    + (f"; os voos recebem também as coordenadas {latitude}, {longitude}" if latitude is not None else "")
                    + ". Nada é gravado em disco, nada é repetido sozinho e a localização do computador nunca é "
                    "descoberta. Os dados recebidos não são confiáveis e não autorizam nada."
                ),
            },
        }

    def _draft(self, parameters):
        self._expire()
        item = self._pending.get(parameters.get("request_id"))
        if (
            not item
            or item["hash"] != parameters.get("payload_hash")
            or item["hash"] != geo_runner.digest({"id": parameters["request_id"], "request": item["request"]})
        ):
            raise ValueError("Revisão expirada, descartada ou alterada.")
        return item

    def action(self, parameters):
        self._draft(parameters)
        return "refresh"

    def summary(self, parameters):
        request = self._draft(parameters)["request"]
        names = ", ".join(SOURCES[layer]["name"] for layer in request["layers"])
        return f"Olho de Deus: consultar {names} uma vez, sob a revisão exibida."

    def discard(self):
        self._pending.clear()

    def reset(self):
        self.discard()
        self._data, self._center = {}, None

    close = reset

    # --- execution --------------------------------------------------------------

    def __call__(self, proposal):
        skipped = {"execution_skipped": True}
        try:
            if proposal.capability != "geo" or proposal.action != "refresh":
                raise ValueError("Ação inválida.")
            item = self._draft(proposal.parameters)
            self._pending.pop(proposal.parameters["request_id"])
        except (ValueError, TypeError, KeyError) as error:
            return ExecutionReceipt(EffectState.FAILED, str(error)[:300], skipped)
        if self._busy:
            return ExecutionReceipt(EffectState.FAILED, "Já há uma consulta em andamento; nada foi enviado.", skipped)
        request = item["request"]
        self._busy = True
        results, failures = {}, []
        try:
            for layer in request["layers"]:
                try:
                    now = self._now()
                    raw = (self._runner or geo_runner.run_layer)(layer, request["latitude"], request["longitude"], now)
                    contacts = validate_contacts(layer, raw, now)
                    results[layer] = {
                        "status": "ok", "fetched_at": now, "source": SOURCES[layer]["name"], "contacts": contacts,
                        "center": [request["latitude"], request["longitude"]] if layer == "flights" else None,
                    }
                except (ValueError, OSError, TypeError, KeyError):
                    failures.append(SOURCES[layer]["name"])
        finally:
            self._busy = False
        for layer, value in results.items():
            self._data[layer] = value
        if request["latitude"] is not None and "flights" in results:
            self._center = [request["latitude"], request["longitude"]]
        if not results:
            return ExecutionReceipt(
                EffectState.FAILED,
                "Nenhuma fonte respondeu com dados válidos (" + ", ".join(failures) + "). Nada foi mantido.",
                {},
            )
        total = sum(len(v["contacts"]) for v in results.values())
        message = f"{len(results)} de {len(request['layers'])} camada(s) atualizada(s), {total} contato(s)."
        if failures:
            message += " Sem dados válidos de: " + ", ".join(failures) + "; os dados anteriores dessas camadas foram mantidos."
        return ExecutionReceipt(EffectState.CONFIRMED, message, {"state_verified": True, "layers": sorted(results)})
