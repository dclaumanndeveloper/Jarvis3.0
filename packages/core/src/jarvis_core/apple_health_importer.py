"""Streaming Apple Health adapter. No Qt, network, extraction or medical inference."""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import tempfile
from threading import Event
import zipfile

MAX_BYTES = 1_000_000_000
MAX_ELEMENTS = 5_000_000
SCHEMA = """
CREATE TABLE IF NOT EXISTS health_item (
 fingerprint TEXT PRIMARY KEY, kind TEXT NOT NULL, item_type TEXT NOT NULL,
 started_at TEXT NOT NULL, group_key TEXT NOT NULL, payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS health_kind ON health_item(kind, started_at);
CREATE INDEX IF NOT EXISTS health_time ON health_item(started_at DESC, fingerprint);
CREATE INDEX IF NOT EXISTS health_group ON health_item(kind, group_key);
PRAGMA user_version=1;
"""


class ImportCancelled(Exception):
    """The user cancelled; history was not changed."""


def default_history() -> Path:
    raise ValueError("Informe explicitamente o banco do projeto ativo.")


def _check(cancel: Event) -> None:
    if cancel.is_set():
        raise ImportCancelled()


def _hash(value) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _tree(element):
    # Canonicalize child order too: metadata ordering doesn't make a new sample.
    return [element.tag, dict(element.attrib), sorted((_tree(c) for c in element), key=_json)]


def _date(value: str) -> str:
    if not value:
        return ""
    try:
        result = datetime.strptime(value, "%Y-%m-%d %H:%M:%S %z")
    except ValueError as exc:
        raise ValueError("Data Apple Saúde inválida; nenhum dado foi salvo.") from exc
    return result.astimezone(timezone.utc).isoformat()


def _number(value: str):
    try:
        number = float(value)
    except ValueError:
        return None  # Categories are strings, never treated as measurements.
    if not math.isfinite(number):
        raise ValueError("Medição não finita no export; nenhum dado foi salvo.")
    return number


def _item(element):
    attrs = dict(element.attrib)
    kind = element.tag
    if kind in {"Record", "Workout", "Correlation"} and not all(attrs.get(key) for key in ("startDate", "endDate")):
        raise ValueError("Registro Apple Saúde sem intervalo de datas.")
    if kind == "Record" and not all(key in attrs for key in ("type", "value")):
        raise ValueError("Medição Apple Saúde sem tipo ou valor.")
    if kind == "ActivitySummary":
        try:
            datetime.strptime(attrs.get("dateComponents", ""), "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError("Resumo Apple Saúde sem data válida.") from exc
    start = (
        _date(attrs.get("startDate", attrs.get("dateComponents", "")))
        if kind != "ActivitySummary"
        else attrs.get("dateComponents", "")
    )
    end = _date(attrs.get("endDate", ""))
    if start and end and datetime.fromisoformat(end) < datetime.fromisoformat(start):
        raise ValueError("Intervalo de saúde invertido; nenhum dado foi salvo.")
    raw = _tree(element)
    fingerprint = _hash(raw)
    normalized = {}
    item_type = attrs.get("type", attrs.get("workoutActivityType", kind))
    group_key = fingerprint
    if kind == "Record":
        value = _number(attrs.get("value", ""))
        unit = attrs.get("unit", "")
        normalized = {"value": value, "unit": {"Cal": "kcal", "count/min": "bpm"}.get(unit, unit)}
    elif kind == "Workout":
        duration = _number(attrs.get("duration", ""))
        unit = attrs.get("durationUnit", "")
        if duration is not None and unit in {"min", "s", "hr"}:
            normalized["duration_minutes"] = duration * {"min": 1, "s": 1 / 60, "hr": 60}[unit]
        metrics = {}
        for statistic in element.findall("WorkoutStatistics"):
            data = statistic.attrib
            value = _number(data.get("sum", ""))
            if value is None:
                continue
            metric, unit = data.get("type", ""), data.get("unit", "")
            if metric == "HKQuantityTypeIdentifierActiveEnergyBurned" and unit in {"Cal", "kcal"}:
                metrics.setdefault("calories_kcal", set()).add(value)
            elif metric in {
                "HKQuantityTypeIdentifierDistanceWalkingRunning",
                "HKQuantityTypeIdentifierDistanceCycling",
            } and unit in {"km", "m"}:
                metrics.setdefault("distance_km", set()).add(value / (1000 if unit == "m" else 1))
        for metric, values in metrics.items():
            if len(values) == 1:
                normalized[metric] = next(iter(values))
        if any(len(values) > 1 for values in metrics.values()):
            normalized["ambiguous_statistics"] = sorted(key for key, values in metrics.items() if len(values) > 1)
        group_key = _hash([start, item_type.casefold(), attrs.get("sourceName", "").casefold()])
    payload = {"attributes": attrs, "xml": raw, "normalized": normalized}
    return fingerprint, kind, item_type, start, group_key, _json(payload)


@contextmanager
def _source(path: Path):
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > 10_000 or sum(i.file_size for i in infos) > MAX_BYTES:
                raise ValueError("ZIP excede o limite de 1 GB / 10.000 entradas.")
            matches = [i for i in infos if i.filename in {"export.xml", "apple_health_export/export.xml"}]
            if len(matches) != 1 or matches[0].flag_bits & 1:
                raise ValueError("ZIP deve conter um único export.xml Apple Saúde, sem senha.")
            with archive.open(matches[0]) as stream:
                yield stream
    else:
        if path.stat().st_size > MAX_BYTES:
            raise ValueError("XML excede o limite de 1 GB.")
        with path.open("rb") as stream:
            yield stream


@dataclass
class Preview:
    path: Path
    counts: dict[str, int]
    duplicates: int
    already_present: int
    conflicts: int
    destination: Path

    def close(self) -> bool:
        try:
            self.path.unlink(missing_ok=True)
            return True
        except OSError:
            return False  # Cleanup failure must not conceal a committed transaction.

    @property
    def total(self):
        return sum(self.counts.values())


def _connect(path: Path, *, readonly=False):
    connection = (
        sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
        if readonly
        else sqlite3.connect(path, timeout=2)
    )
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if (
        readonly
        and version == 0
        and not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone()
    ):
        # A cancelled first save can leave an empty SQLite file. Expose an
        # empty TEMP view without modifying that file; a later save can retry.
        connection.execute(
            "CREATE TEMP TABLE health_item (fingerprint TEXT, kind TEXT, item_type TEXT, started_at TEXT, group_key TEXT, payload TEXT)"
        )
    elif readonly and version != 1:
        connection.close()
        raise ValueError("Versão do histórico de saúde não suportada.")
    return connection


def _conflicts(connection):
    return connection.execute(
        "SELECT count(*) FROM (SELECT group_key FROM health_item WHERE kind='Workout' GROUP BY group_key HAVING count(*)>1)"
    ).fetchone()[0]


def prepare_import(
    path: Path, destination: Path | None = None, *, cancel: Event | None = None, progress=None
) -> Preview:
    """Stage and validate an entire export; never writes the health history."""
    from defusedxml.ElementTree import iterparse

    cancel = cancel if cancel is not None else Event()
    destination = destination if destination is not None else default_history()
    # Private OS temporary file, not next to the selected export or in the repo.
    fd, filename = tempfile.mkstemp(prefix="jarvis-health-", suffix=".sqlite3")
    os.close(fd)
    stage = Path(filename)
    connection = _connect(stage)
    try:
        connection.executescript(SCHEMA)
        scanned, duplicates, depth, root = 0, 0, 0, None
        child_elements = 0
        child_chars = 0
        with _source(Path(path)) as stream:
            for event, element in iterparse(
                stream, events=("start", "end"), forbid_entities=True, forbid_external=True
            ):
                _check(cancel)
                if event == "start":
                    depth += 1
                    if depth == 2:
                        child_elements = 0
                        child_chars = 0
                    child_chars += sum(len(k) + len(v) for k, v in element.attrib.items())
                    if child_chars > 2_000_000:
                        raise ValueError("Um grupo XML excede dois milhões de caracteres em atributos.")
                    child_elements += 1
                    if child_elements > 10000:
                        raise ValueError("Um grupo XML excede 10.000 elementos.")
                    if depth == 1:
                        root = element
                        if element.tag != "HealthData":
                            raise ValueError("Este XML não é um export Apple Saúde (HealthData).")
                    if depth > 32 or any(len(v) > 65536 for v in element.attrib.values()):
                        raise ValueError("Estrutura XML excede os limites do importador.")
                    continue
                scanned += 1
                if scanned > MAX_ELEMENTS:
                    raise ValueError("Export excede cinco milhões de elementos.")
                # Nested Record copies are inserted with the same fingerprint;
                # clear only whole root children to preserve correlation/workout trees.
                if element.tag == "Record" or (
                    depth == 2 and element.tag in {"Workout", "ActivitySummary", "Correlation"}
                ):
                    row = _item(element)
                    if connection.execute("INSERT OR IGNORE INTO health_item VALUES (?,?,?,?,?,?)", row).rowcount == 0:
                        duplicates += 1
                if depth == 2:
                    root.clear()
                depth -= 1
                if scanned % 1000 == 0 and progress:
                    progress(scanned)
        connection.commit()
        counts = dict(connection.execute("SELECT kind,count(*) FROM health_item GROUP BY kind"))
        already = 0
        conflicts = _conflicts(connection)
        if destination.exists():
            with closing(_connect(destination, readonly=True)) as existing:
                for fingerprints in _batches(connection):
                    _check(cancel)
                    already += existing.execute(
                        # B608 is suppressed: only the number of bound-value
                        # placeholders is generated; fingerprint values remain
                        # parameters and are never interpolated into SQL text.
                        f"SELECT count(*) FROM health_item WHERE fingerprint IN ({','.join('?' for _ in fingerprints)})",  # nosec B608
                        fingerprints,
                    ).fetchone()[0]
                # Count union conflicts, including cross-import collisions.
                for row in existing.execute("SELECT * FROM health_item WHERE kind='Workout'"):
                    _check(cancel)
                    connection.execute("INSERT OR IGNORE INTO health_item VALUES (?,?,?,?,?,?)", row)
                conflicts = _conflicts(connection)
                connection.rollback()  # Existing rows are only used for preview.
        _check(cancel)
        return Preview(stage, counts, duplicates, already, conflicts, destination)
    except Exception:
        connection.close()
        stage.unlink(missing_ok=True)
        raise
    finally:
        connection.close()


def _batches(connection):
    cursor = connection.execute("SELECT fingerprint FROM health_item")
    while rows := cursor.fetchmany(500):
        yield [row[0] for row in rows]


def commit_import(preview: Preview, *, cancel: Event | None = None, progress=None) -> int:
    """One SQLite transaction, including schema; cancellation rolls back all rows."""
    cancel = cancel if cancel is not None else Event()
    _check(cancel)
    preview.destination.parent.mkdir(parents=True, exist_ok=True)
    existed = preview.destination.exists()
    stage = _connect(preview.path, readonly=True)
    try:
        target = _connect(preview.destination)
        if not existed:
            try:
                preview.destination.chmod(0o600)
            except OSError:
                pass  # Windows relies on inherited account ACLs.
    except Exception:
        stage.close()
        raise
    try:
        version = target.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, 1) or (
            version == 0 and target.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone()
        ):
            raise ValueError("Versão do histórico de saúde não suportada.")
        target.execute("BEGIN IMMEDIATE")
        for statement in SCHEMA.split(";"):
            if statement.strip():
                target.execute(statement)
        added = scanned = 0
        cursor = stage.execute("SELECT * FROM health_item")
        while rows := cursor.fetchmany(500):
            _check(cancel)
            before = target.total_changes
            target.executemany("INSERT OR IGNORE INTO health_item VALUES (?,?,?,?,?,?)", rows)
            added += target.total_changes - before
            scanned += len(rows)
            if progress:
                progress(scanned)
        _check(cancel)
        target.commit()
        return added
    except Exception:
        target.rollback()
        # Do not delete a database another importer could have opened concurrently.
        raise
    finally:
        stage.close()
        target.close()


def history_summary(destination: Path | None = None):
    destination = destination if destination is not None else default_history()
    if not destination.exists():
        return {}, 0
    with closing(_connect(destination, readonly=True)) as connection:
        return dict(connection.execute("SELECT kind,count(*) FROM health_item GROUP BY kind")), _conflicts(connection)


def history_page(destination: Path | None = None, *, offset=0, conflicts_only=False, limit=50, item_type_filter=""):
    destination = destination if destination is not None else default_history()
    if not destination.exists():
        return []
    if offset < 0 or not 1 <= limit <= 100:
        raise ValueError("Página inválida.")
    with closing(_connect(destination, readonly=True)) as connection:
        clause = (
            "WHERE kind='Workout' AND group_key IN (SELECT group_key FROM health_item WHERE kind='Workout' GROUP BY group_key HAVING count(*)>1)"
            if conflicts_only
            else ""
        )
        params = []
        if item_type_filter:
            clause += (" AND " if clause else "WHERE ") + "instr(lower(item_type), lower(?)) > 0"
            params.append(item_type_filter[:120])
        rows = connection.execute(
            # B608 is suppressed: `clause` contains only fixed clauses; user
            # filters stay bound in `params`.
            f"SELECT kind,item_type,started_at,payload FROM health_item {clause} ORDER BY started_at DESC,fingerprint LIMIT ? OFFSET ?",  # nosec B608
            (*params, limit, offset),
        ).fetchall()
        return [{"kind": r[0], "type": r[1], "start": r[2], **json.loads(r[3])} for r in rows]

