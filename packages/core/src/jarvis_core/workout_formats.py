"""Formatos de treinos portados do Jarvis 2.0; sem UI, IA ou rede."""
from __future__ import annotations
import csv
import io
import json
import math
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

_MAX_FILE_BYTES = 2 * 1024 * 1024
_MAX_SESSIONS = 1000

@dataclass(frozen=True)
class Workout:
    started_at: datetime
    activity: str
    source: str
    duration_minutes: float
    distance_km: float | None = None
    heart_rate_max_bpm: float | None = None
    calories_kcal: float | None = None
    stress_score: float | None = None
    recovery_percent: float | None = None


def _number(value: object, name: str, upper: float, *, required: bool = False) -> float | None:
    if value is None and not required:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} deve ser numérico")
    result = float(value)
    if not math.isfinite(result) or result < 0 or result > upper:
        raise ValueError(f"{name} fora do intervalo aceito")
    return result


def load_workouts(path: Path) -> list[Workout]:
    """Load a small, local JSON export with explicit source and timezone."""
    file_path = Path(path)
    with file_path.open("rb") as stream:
        raw = stream.read(_MAX_FILE_BYTES + 1)
    if len(raw) > _MAX_FILE_BYTES:
        raise ValueError("arquivo de treinos excede 2 MiB")
    payload = json.loads(raw.decode("utf-8-sig"))
    return parse_workouts(payload)


def parse_workouts(payload: object) -> list[Workout]:
    """Validate the native schema, including per-session source provenance."""
    if (
        not isinstance(payload, dict)
        or type(payload.get("schema_version")) is not int
        or payload["schema_version"] != 1
    ):
        raise ValueError("versão ou estrutura do arquivo de treinos inválida")
    source = payload.get("source")
    sessions = payload.get("sessions")
    if not isinstance(source, str) or not source.strip() or len(source) > 80:
        raise ValueError("fonte dos treinos ausente")
    if not isinstance(sessions, list) or len(sessions) > _MAX_SESSIONS:
        raise ValueError("lista de treinos inválida")

    records: list[Workout] = []
    seen: set[Workout] = set()
    for item in sessions:
        if not isinstance(item, dict):
            raise ValueError("treino inválido")
        record_source = item.get("source", source)
        if not isinstance(record_source, str) or not record_source.strip() or len(record_source) > 80:
            raise ValueError("fonte do treino inválida")
        timestamp = item.get("started_at")
        if not isinstance(timestamp, str):
            raise ValueError("data do treino ausente")
        try:
            started_at = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("data do treino inválida") from exc
        if started_at.tzinfo is None or started_at.utcoffset() is None:
            raise ValueError("data do treino deve incluir fuso horário")
        activity = item.get("activity")
        if not isinstance(activity, str) or not activity.strip() or len(activity) > 80:
            raise ValueError("atividade do treino inválida")
        duration = _number(item.get("duration_minutes"), "duração", 1440, required=True)
        if duration == 0:
            raise ValueError("duração deve ser maior que zero")
        distance = _number(item.get("distance_km"), "distância", 1000)
        heart_rate = _number(item.get("heart_rate_max_bpm"), "pico de frequência cardíaca", 300)
        calories = _number(item.get("calories_kcal"), "calorias", 20000)
        stress = _number(item.get("stress_score"), "índice de estresse", 1000)
        recovery = _number(item.get("recovery_percent"), "recuperação", 100)
        record = Workout(
            started_at=started_at,
            activity=activity.strip(),
            source=record_source.strip(),
            duration_minutes=duration,
            distance_km=distance,
            heart_rate_max_bpm=heart_rate,
            calories_kcal=calories,
            stress_score=stress,
            recovery_percent=recovery,
        )
        if record not in seen:
            records.append(record)
            seen.add(record)
    return sorted(records, key=lambda record: record.started_at)



_ALIASES = {
    "started_at": ("started_at", "data_inicio", "timestamp"),
    "activity": ("activity", "atividade", "esporte"),
    "source": ("source", "fonte"),
    "duration_minutes": ("duration_minutes", "duracao_minutos"),
    "duration_seconds": ("duration_seconds", "duracao_segundos"),
    "distance_km": ("distance_km", "distancia_km"),
    "distance_m": ("distance_m", "distancia_metros"),
    "heart_rate_max_bpm": ("heart_rate_max_bpm", "frequencia_cardiaca_maxima"),
    "calories_kcal": ("calories_kcal", "calorias_kcal"),
    "stress_score": ("stress_score", "estresse"),
    "recovery_percent": ("recovery_percent", "recuperacao_percentual"),
}


def _normalize_row(row: object, *, csv_numbers: bool) -> dict:
    if not isinstance(row, dict):
        raise ValueError("cada treino deve ser um objeto ou uma linha CSV")
    normalized = {}
    for field, aliases in _ALIASES.items():
        values = [row[key] for key in aliases if key in row and row[key] not in (None, "")]
        if len(values) > 1:
            raise ValueError(f"colunas repetidas para {field}")
        if not values:
            continue
        value = values[0]
        if field not in ("started_at", "activity", "source") and csv_numbers:
            try:
                value = float(value.strip().replace(",", "."))
            except (ValueError, AttributeError) as exc:
                raise ValueError(f"valor numérico inválido em {field}") from exc
        normalized[field] = value
    for original, target, factor in (
        ("duration_seconds", "duration_minutes", 60),
        ("distance_m", "distance_km", 1000),
    ):
        if original in normalized:
            if target in normalized:
                raise ValueError(f"informe apenas uma unidade para {target}")
            value = normalized.pop(original)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"valor numérico inválido em {original}")
            normalized[target] = value / factor
    return normalized


def read_export(path: Path, source: str | None = None, *, raw: bytes) -> list[Workout]:
    """Accept native JSON, a JSON list, or CSV with documented column names."""
    if len(raw) > _MAX_FILE_BYTES:
        raise ValueError("arquivo de treinos excede 2 MiB")
    text = raw.decode("utf-8-sig")
    default_source = source or path.name
    if path.suffix.lower() == ".json":
        payload = json.loads(text)
        if isinstance(payload, dict):
            if "schema_version" in payload and (
                type(payload["schema_version"]) is not int or payload["schema_version"] != 1
            ):
                raise ValueError("versão do arquivo de treinos não suportada")
            default_source = source or payload.get("source", payload.get("fonte", default_source))
            rows = payload.get("sessions", payload.get("treinos"))
        else:
            rows = payload
        csv_numbers = False
    elif path.suffix.lower() == ".csv":
        try:
            dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t")
        except csv.Error as exc:
            raise ValueError("CSV precisa de cabeçalho e separador vírgula, ponto e vírgula ou tab") from exc
        reader = csv.DictReader(io.StringIO(text), dialect=dialect, strict=True)
        if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ValueError("cabeçalho CSV ausente ou duplicado")
        rows = []
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError("linha CSV tem quantidade incorreta de colunas")
            rows.append(row)
            if len(rows) > _MAX_SESSIONS:
                raise ValueError("arquivo excede 1000 treinos")
        csv_numbers = True
    else:
        raise ValueError("selecione um arquivo .json ou .csv")
    if not isinstance(rows, list) or not rows or len(rows) > _MAX_SESSIONS:
        raise ValueError("arquivo deve conter de 1 a 1000 treinos")
    return parse_workouts(
        {
            "schema_version": 1,
            "source": default_source,
            "sessions": [_normalize_row(row, csv_numbers=csv_numbers) for row in rows],
        }
    )



