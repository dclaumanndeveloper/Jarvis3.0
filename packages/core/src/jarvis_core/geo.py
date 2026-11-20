"""Public observations for the Earth panel ("Olho de Deus"): earthquakes, the ISS, flights, ships and traffic.

Every refresh is a reviewed, one-use request. Nothing here polls, runs at startup, persists data or
discovers the computer's location; only coordinates the user typed leave the computer, and only to the
fixed hosts listed in ``SOURCES``. Provider records are untrusted data and never authorize anything.
"""

from __future__ import annotations

import base64
import math
import re
import secrets
from datetime import datetime
import time
from copy import deepcopy

from .receipts import EffectState, ExecutionReceipt
from . import geo_runner
from .geo_image import (
    CAMERA_ID,
    MAX_SIDE,
    caltrans_id,
    image_info,
    image_target,
    singapore_id,
    tfl_id,
)

MAX_CONTACTS = 500
RADIUS_KM = 463
MAX_LAYERS = 7
MAX_IMAGES = 4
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
    "ships": {
        "name": "Fintraffic AIS",
        "host": "meri.digitraffic.fi",
        "path": "/api/ais/v1/locations",
        "sends": "nada além do seu endereço IP; o recorte ao redor das coordenadas é feito neste computador",
        "scope": "embarcações AIS da cobertura finlandesa, em até 463 km das coordenadas (fora da Finlândia o resultado tende a ser vazio)",
    },
    "traffic": {
        "name": "Fintraffic TMS",
        "host": "tie.digitraffic.fi",
        "path": "/api/tms/v1/stations",
        "extra_path": "/api/tms/v1/stations/data",
        "sends": "nada além do seu endereço IP; o recorte ao redor das coordenadas é feito neste computador",
        "scope": "medidores de velocidade média em 5 min das estradas finlandesas, em até 463 km das coordenadas (fora da Finlândia o resultado tende a ser vazio)",
    },
    "cameras": {
        "name": "Fintraffic câmeras",
        "host": "tie.digitraffic.fi",
        "path": "/api/weathercam/v1/stations",
        "sends": "nada além do seu endereço IP; o recorte ao redor das coordenadas é feito neste computador",
        "scope": "cadastro de câmeras rodoviárias finlandesas, em até 463 km das coordenadas; imagens só sob revisão própria (fora da Finlândia o resultado tende a ser vazio)",
    },
    "cameras_ca": {
        "name": "Caltrans D4 câmeras",
        "host": "cwwp2.dot.ca.gov",
        "path": "/data/d4/cctv/cctvStatusD04.json",
        "sends": "nada além do seu endereço IP; o recorte ao redor das coordenadas é feito neste computador",
        "scope": "cadastro de câmeras rodoviárias da Caltrans, distrito 4 (região da baía de São Francisco), em até 463 km das coordenadas; imagens só sob revisão própria (fora dessa região o resultado tende a ser vazio)",
    },
    "cameras_sg": {
        "name": "LTA Singapura câmeras",
        "host": "api.data.gov.sg",
        "path": "/v1/transport/traffic-images",
        "sends": "nada além do seu endereço IP; o recorte ao redor das coordenadas é feito neste computador",
        "scope": "câmeras de trânsito de Singapura (dados abertos da LTA), em até 463 km das coordenadas; imagens só sob revisão própria (fora de Singapura o resultado tende a ser vazio)",
    },
    "cameras_uk": {
        "name": "TfL JamCams",
        "host": "api.tfl.gov.uk",
        "path": "/Place/Type/JamCam",
        "sends": "nada além do seu endereço IP; o recorte ao redor das coordenadas é feito neste computador",
        "scope": "câmeras de trânsito de Londres (dados abertos do TfL), em até 463 km das coordenadas; imagens só sob revisão própria (fora da região de Londres o resultado tende a ser vazio)",
    },
}
LAYER_ORDER = (
    "earthquakes", "satellites", "flights", "ships", "traffic", "cameras", "cameras_ca", "cameras_sg", "cameras_uk",
)
CAMERA_LAYERS = ("cameras", "cameras_ca", "cameras_sg", "cameras_uk")
REGIONAL = frozenset({"flights", "ships", "traffic", *CAMERA_LAYERS})  # need the coordinates the user typed
LOCAL_FILTER = frozenset({"ships", "traffic", *CAMERA_LAYERS})  # the 463 km cut is made here, not by the provider


class GeoError(ValueError):
    """User-facing, safe message."""


def number(value, minimum, maximum):
    """Reject booleans, non-finite values and out-of-range numbers."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Número inválido.")
    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError("Número fora do intervalo.")
    return float(value)


def moment(value, now):
    """Timestamps from providers: epoch seconds or timezone-aware ISO text."""
    if isinstance(value, str):
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if date.tzinfo is None:
            raise ValueError("Horário sem fuso.")
        value = date.timestamp()
    return number(value, 0, now + 300)


def distance_km(lat, lon, center_lat, center_lon):
    lat, center = math.radians(lat), math.radians(center_lat)
    dlat, dlon = lat - center, math.radians(lon - center_lon)
    a = math.sin(dlat / 2) ** 2 + math.cos(lat) * math.cos(center) * math.sin(dlon / 2) ** 2
    return 12742 * math.asin(math.sqrt(min(1, max(0, a))))


def label(value):
    return "".join(c for c in str(value or "")[:160] if c.isprintable()).strip()


def path_for(layer, latitude, longitude):
    return SOURCES[layer]["path"].format(lat=f"{latitude:.5f}", lon=f"{longitude:.5f}")


def parse_contacts(layer, payload, now, *, extra=None, center=None):
    """Normalize provider records; a malformed record is omitted, never trusted.

    ``extra`` carries the second response of ``traffic`` (measurements); ``center`` is the
    (latitude, longitude) used to cut ``ships`` and ``traffic`` to ``RADIUS_KM`` here.
    """
    if layer == "cameras_uk" and isinstance(payload, list):
        payload = {"places": payload}  # TfL answers with a bare JSON array
    if not isinstance(payload, dict):
        raise ValueError("Resposta inválida.")
    measurements = {}
    if layer == "traffic":
        if not isinstance(extra, dict) or not isinstance(extra.get("stations"), list):
            raise ValueError("Medições inválidas.")
        measurements = {
            row["id"]: row for row in extra["stations"] if isinstance(row, dict) and isinstance(row.get("id"), int)
        }
    if layer in LOCAL_FILTER and center is None:
        raise ValueError("Coordenadas ausentes.")
    if layer == "flights":
        records = payload.get("ac", payload.get("aircraft"))
    elif layer in ("earthquakes", "ships", "traffic", "cameras"):
        records = payload.get("features")
    elif layer == "cameras_ca":
        records = payload.get("data")
    elif layer == "cameras_sg":
        items = payload.get("items")
        first = items[0] if isinstance(items, list) and items and isinstance(items[0], dict) else {}
        records = first.get("cameras")
    elif layer == "cameras_uk":
        records = payload.get("places") if isinstance(payload.get("places"), list) else None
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
            elif layer == "ships":
                lon, lat, *_ = record["geometry"]["coordinates"]
                props = record["properties"]
                mmsi = str(props["mmsi"])
                if not re.fullmatch(r"[1-9]\d{8}", mmsi):
                    raise ValueError("MMSI inválido.")
                observed = moment(number(props["timestampExternal"], 0, (now + 300) * 1000) / 1000, now)
                speed = number(props["sog"], 0, 102.2)
                identity, name = mmsi, f"MMSI {mmsi}"
                detail = f"AIS · velocidade {speed:g} nós · cobertura finlandesa"
            elif layer == "cameras_ca":
                row = record["cctv"]
                if row["inService"] not in (True, "true"):
                    continue
                location = row["location"]
                lat, lon = number(float(location["latitude"]), -90, 90), number(float(location["longitude"]), -180, 180)
                identity = caltrans_id(row["imageData"]["static"]["currentImageURL"])
                name = label(location.get("locationName") or identity)
                observed = moment(float(row["recordTimestamp"]["recordEpoch"]), now)
                detail = "Câmera rodoviária da Caltrans · cadastro; imagem somente sob revisão própria"
            elif layer == "cameras_sg":
                location = record["location"]
                lat, lon = location["latitude"], location["longitude"]
                identity = singapore_id(record["image"])
                name = "Câmera " + label(record["camera_id"]) + " · Singapura"
                observed = moment(record["timestamp"], now)
                detail = "Câmera de trânsito da LTA · cadastro; imagem somente sob revisão própria"
            elif layer == "cameras_uk":
                lat, lon = record["lat"], record["lon"]
                props = {
                    item["key"]: item for item in record["additionalProperties"] if isinstance(item, dict)
                }
                if props["available"]["value"] != "true":
                    continue
                identity = tfl_id(props["imageUrl"]["value"])
                name = label(record.get("commonName") or identity)
                observed = moment(props["imageUrl"]["modified"], now)
                detail = (
                    "JamCam do TfL · cadastro (a data é a do cadastro, não a da imagem); "
                    "imagem somente sob revisão própria"
                )
            elif layer == "cameras":
                lon, lat, *_ = record["geometry"]["coordinates"]
                props = record["properties"]
                if props.get("collectionStatus") != "GATHERING":
                    continue
                preset = next(
                    item for item in props["presets"]
                    if isinstance(item, dict) and item.get("inCollection") is True
                    and isinstance(item.get("id"), str) and CAMERA_ID.fullmatch(item["id"])
                )
                identity, name = preset["id"], label(props.get("name") or preset["id"])
                observed = moment(props["dataUpdatedTime"], now)
                detail = "Câmera rodoviária · cadastro; imagem somente sob revisão própria"
            elif layer == "traffic":
                lon, lat, *_ = record["geometry"]["coordinates"]
                props = record["properties"]
                if props.get("collectionStatus") != "GATHERING":
                    continue
                data = measurements.get(props["id"], {})
                speeds = [
                    item for item in data.get("sensorValues", [])
                    if isinstance(item, dict)
                    and re.fullmatch(r"KESKINOPEUS_5MIN_LIUKUVA_SUUNTA[12]", str(item.get("name", "")))
                    and item.get("unit") == "km/h"
                ]
                if not speeds:
                    continue
                values = [number(item["value"], 0, 250) for item in speeds]
                observed = min(moment(item["measuredTime"], now) for item in speeds)
                identity = str(props["id"])
                name = label(props.get("name") or identity)
                detail = "Velocidade média medida em 5 min · sentidos " + " · ".join(
                    f"{item['name'][-1]}: {value:g} km/h" for item, value in zip(speeds, values, strict=True)
                )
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
        except (KeyError, TypeError, ValueError, IndexError, StopIteration):
            continue
        if len(contacts) >= MAX_CONTACTS and layer not in LOCAL_FILTER:
            break
    if records and not contacts:
        raise ValueError("Nenhuma observação válida.")
    if layer in LOCAL_FILTER:
        near = sorted(
            ((distance_km(c["lat"], c["lon"], center[0], center[1]), c) for c in contacts), key=lambda pair: pair[0]
        )
        contacts = [c for distance, c in near if distance <= RADIUS_KM][:MAX_CONTACTS]
    return contacts


def validate_contacts(layer, contacts, now, center=None):
    """The core never trusts the worker's output either: same limits, same fields."""
    if not isinstance(contacts, list) or len(contacts) > MAX_CONTACTS:
        raise ValueError("Contatos inválidos.")
    keys = {"id", "layer", "label", "lat", "lon", "observed_at", "detail", "source"}
    result = []
    for item in contacts:
        if not isinstance(item, dict) or set(item) != keys or item["layer"] != layer:
            raise ValueError("Contato inválido.")
        lat, lon = number(item["lat"], -90, 90), number(item["lon"], -180, 180)
        if layer in LOCAL_FILTER and (center is None or distance_km(lat, lon, center[0], center[1]) > RADIUS_KM + 1):
            raise ValueError("Contato fora do raio consultado.")
        result.append(
            {
                "id": label(item["id"]),
                "layer": layer,
                "label": label(item["label"]),
                "lat": lat,
                "lon": lon,
                "observed_at": number(item["observed_at"], 0, now + 300),
                "detail": label(item["detail"]),
                "source": SOURCES[layer]["name"],
            }
        )
    return result


class GeoPanel:
    """Executor for capability ``geo``. No polling, no startup traffic, RAM only."""

    def __init__(self, *, clock=time.monotonic, now=time.time, runner=None, image_runner=None):
        self._clock, self._now = clock, now
        self._runner, self._image_runner = runner, image_runner
        self._images = {}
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
            "images": {
                key: {name: value[name] for name in ("fetched_at", "mime", "width", "height", "size")}
                for key, value in self._images.items()
            },
            "center": self._center,
            "busy": self._busy,
            "max_contacts": MAX_CONTACTS,
        }

    # --- review -----------------------------------------------------------------

    def _expire(self):
        now = self._clock()
        self._pending = {key: item for key, item in self._pending.items() if item["expires"] > now}

    def _prepare_image(self, payload):
        self._expire()
        if len(self._pending) >= 3:
            raise GeoError("Descarte as revisões anteriores antes de preparar outra.")
        identity = payload.get("camera_id")
        owners = {
            item["id"]: layer for layer in CAMERA_LAYERS for item in self._data.get(layer, {}).get("contacts", [])
        }
        if not isinstance(identity, str) or identity not in owners:
            raise GeoError("Escolha uma câmera da lista já consultada.")
        owner = owners[identity]
        host, path = image_target(identity)
        request = {"image": identity}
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
                        "layer": owner,
                        "source": SOURCES[owner]["name"],
                        "host": host,
                        "url": "https://" + host + path,
                        "extra_url": None,
                        "scope": f"uma imagem estática da câmera {identity}",
                        "sends": "nada além do seu endereço IP e da câmera pedida",
                    }
                ],
                "center": None,
                "effect": (
                    "Baixa uma única imagem JPEG ou PNG do endereço acima, uma vez, por HTTPS, sem redirecionamentos "
                    f"e sem cookies, com no máximo 2 MiB e {MAX_SIDE}x{MAX_SIDE} pixels. O provedor vê o seu endereço IP, o "
                    "horário e qual câmera você pediu. A imagem fica só na memória (até "
                    f"{MAX_IMAGES}), é mostrada como figura, não é interpretada por IA e não autoriza nada. A câmera "
                    "pode mostrar pessoas ou veículos; a imagem pode ser mais antiga que o cadastro."
                ),
            },
        }

    def image(self, identity):
        item = self._images.get(identity) if isinstance(identity, str) else None
        if item is None:
            raise GeoError("Imagem não disponível; consulte-a de novo sob revisão.")
        return {
            **{name: item[name] for name in ("fetched_at", "mime", "width", "height", "size")},
            "base64": base64.b64encode(item["data"]).decode("ascii"),
        }

    def prepare(self, action, payload):
        if action == "image" and isinstance(payload, dict):
            return self._prepare_image(payload)
        if action != "refresh" or not isinstance(payload, dict):
            raise GeoError("Ação inválida.")
        self._expire()
        if len(self._pending) >= 3:
            raise GeoError("Descarte as revisões anteriores antes de preparar outra.")
        layers = payload.get("layers")
        if (
            not isinstance(layers, list)
            or not 1 <= len(layers) <= MAX_LAYERS
            or len(set(map(str, layers))) != len(layers)
            or any(layer not in SOURCES for layer in layers)
        ):
            raise GeoError("Escolha de 1 a 7 camadas: terremotos, ISS, voos, navios, trânsito ou câmeras.")
        layers = [layer for layer in LAYER_ORDER if layer in layers]
        latitude = longitude = None
        if REGIONAL.intersection(layers):
            try:
                latitude = round(number(payload.get("latitude"), -90, 90), 5)
                longitude = round(number(payload.get("longitude"), -180, 180), 5)
            except ValueError:
                raise GeoError("Informe latitude (-90 a 90) e longitude (-180 a 180) para voos, navios ou trânsito.") from None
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
                        "url": "https://" + SOURCES[layer]["host"] + path_for(layer, latitude or 0, longitude or 0),
                        "extra_url": "https://" + SOURCES[layer]["host"] + SOURCES[layer]["extra_path"]
                        if "extra_path" in SOURCES[layer] else None,
                        "scope": SOURCES[layer]["scope"],
                        "sends": SOURCES[layer]["sends"],
                    }
                    for layer in layers
                ],
                "center": [latitude, longitude] if latitude is not None else None,
                "effect": (
                    "Consulta cada fonte acima, uma vez, por HTTPS, sem redirecionamentos e sem cookies. Cada provedor "
                    "vê o seu endereço IP e o horário da consulta"
                    + (f"; os voos recebem também as coordenadas {latitude}, {longitude}" if "flights" in layers else "")
                    + ("; navios e trânsito são recortados aqui, sem enviar as coordenadas" if LOCAL_FILTER.intersection(layers) else "")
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
        if "image" in request:
            return f"Olho de Deus: baixar uma imagem da câmera {request['image']} uma vez, sob a revisão exibida."
        names = ", ".join(SOURCES[layer]["name"] for layer in request["layers"])
        return f"Olho de Deus: consultar {names} uma vez, sob a revisão exibida."

    def discard(self):
        self._pending.clear()

    def reset(self):
        self.discard()
        self._data, self._center, self._images = {}, None, {}

    close = reset

    # --- execution --------------------------------------------------------------

    def _fetch_image(self, identity, skipped):
        if self._busy:
            return ExecutionReceipt(EffectState.FAILED, "Já há uma consulta em andamento; nada foi enviado.", skipped)
        self._busy = True
        try:
            now = self._now()
            try:
                data = (self._image_runner or geo_runner.run_image)(identity)
                mime, width, height = image_info(data)
            except (ValueError, OSError, TypeError) as error:
                return ExecutionReceipt(
                    EffectState.FAILED, ("Imagem não obtida: " + str(error))[:300] + " Nada foi mantido.", {}
                )
            self._images.pop(identity, None)
            while len(self._images) >= MAX_IMAGES:
                self._images.pop(next(iter(self._images)))
            self._images[identity] = {
                "data": bytes(data), "fetched_at": now, "mime": mime, "width": width, "height": height, "size": len(data),
            }
        finally:
            self._busy = False
        return ExecutionReceipt(
            EffectState.CONFIRMED, f"Imagem da câmera {identity} obtida ({width}x{height}, {len(data)} bytes).",
            {"state_verified": True, "image": identity},
        )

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
        if "image" in request:
            return self._fetch_image(request["image"], skipped)
        self._busy = True
        results, failures = {}, []
        try:
            for layer in request["layers"]:
                try:
                    now = self._now()
                    raw = (self._runner or geo_runner.run_layer)(layer, request["latitude"], request["longitude"], now)
                    center = (request["latitude"], request["longitude"]) if layer in LOCAL_FILTER else None
                    contacts = validate_contacts(layer, raw, now, center)
                    results[layer] = {
                        "status": "ok", "fetched_at": now, "source": SOURCES[layer]["name"], "contacts": contacts,
                        "center": [request["latitude"], request["longitude"]] if layer in REGIONAL else None,
                    }
                except (ValueError, OSError, TypeError, KeyError):
                    failures.append(SOURCES[layer]["name"])
        finally:
            self._busy = False
        for layer, value in results.items():
            self._data[layer] = value
        if request["latitude"] is not None and REGIONAL.intersection(results):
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
