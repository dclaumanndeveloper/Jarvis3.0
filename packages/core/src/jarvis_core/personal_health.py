"""Read-only personal health summaries, per source. No diagnosis or cloud calls."""

from __future__ import annotations

from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from . import apple_health_importer as health

METRICS = {
    "Passos": "HKQuantityTypeIdentifierStepCount",
    "Frequência cardíaca": "HKQuantityTypeIdentifierHeartRate",
    "Peso": "HKQuantityTypeIdentifierBodyMass",
    "Água registrada": "HKQuantityTypeIdentifierDietaryWater",
    "Energia ativa": "HKQuantityTypeIdentifierActiveEnergyBurned",
}


def _date(value):
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S %z").astimezone(timezone.utc)


def _union(intervals):
    end = None
    seconds = 0
    for start, stop in sorted(intervals):
        if end is None or start >= end:
            seconds += (stop - start).total_seconds()
        elif stop > end:
            seconds += (stop - end).total_seconds()
        end = max(end, stop) if end is not None else stop
    return seconds


class PersonalHealthService:
    def __init__(self, destination: Path | None = None):
        self.destination = destination

    def latest_workout(self):
        """Return the latest imported workout without choosing conflicting variants."""
        destination = self.destination if self.destination is not None else health.default_history()
        if not destination.exists():
            return None
        with closing(health._connect(destination, readonly=True)) as db:
            row = db.execute(
                "SELECT group_key,payload FROM health_item WHERE kind='Workout' " "ORDER BY started_at DESC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            group_key, payload = row
            variants = db.execute(
                "SELECT COUNT(*) FROM health_item WHERE kind='Workout' AND group_key=?",
                (group_key,),
            ).fetchone()[0]
            return {"payload": json.loads(payload), "conflicting_variants": variants > 1}

    def query(self, topic: str, start: datetime, end: datetime, *, cancel=None):
        if start.tzinfo is None or end.tzinfo is None or not start < end or end - start > timedelta(days=366):
            raise ValueError("Selecione um período com timezone de até 366 dias.")
        start, end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
        destination = self.destination if self.destination is not None else health.default_history()
        if not destination.exists():
            if topic == "Treinos":
                return {"topic": topic, "groups": 0, "conflicts": 0, "variants": 0, "unambiguous": 0}
            return {"topic": topic, "groups": []}
        with closing(health._connect(destination, readonly=True)) as db:
            if cancel is not None:
                db.set_progress_handler(lambda: int(cancel.is_set()), 1000)
            if topic == "Treinos":
                rows = db.execute(
                    "SELECT group_key,payload FROM health_item WHERE kind='Workout' AND started_at>=? AND started_at<? ORDER BY started_at",
                    (start.isoformat(), end.isoformat()),
                )
                variants = defaultdict(list)
                for key, payload in rows:
                    variants[key].append(json.loads(payload))
                return {
                    "topic": topic,
                    "groups": len(variants),
                    "conflicts": sum(len(group) > 1 for group in variants.values()),
                    "variants": sum(map(len, variants.values())),
                    "unambiguous": sum(len(group) == 1 for group in variants.values()),
                }
            item_type = "HKCategoryTypeIdentifierSleepAnalysis" if topic == "Sono" else METRICS.get(topic)
            if not item_type:
                raise ValueError("Consulta de saúde desconhecida.")
            # Sleep intervals may begin before the window and end inside it.
            lower = ""  # All interval metrics may overlap the start boundary.
            rows = db.execute(
                "SELECT payload FROM health_item WHERE kind='Record' AND item_type=? AND started_at>=? AND started_at<? ORDER BY started_at",
                (item_type, lower, end.isoformat()),
            )
            groups = defaultdict(list)
            relevant = 0
            for (payload,) in rows:
                if cancel is not None and cancel.is_set():
                    raise health.ImportCancelled()
                data = json.loads(payload)
                attrs = data["attributes"]
                begin, stop = _date(attrs["startDate"]), _date(attrs["endDate"])
                if stop < start or (stop == start and begin < stop):
                    continue
                relevant += 1
                if relevant > 100_000:
                    raise ValueError("Consulta excede 100.000 amostras; reduza o período.")
                key = (
                    attrs.get("sourceName", "Sem fonte"),
                    attrs.get("device", ""),
                    data["normalized"].get("unit", ""),
                )
                groups[key].append((max(begin, start), min(stop, end), data))
            output = []
            for (source, device, unit), samples in groups.items():
                group = {"source": source, "device": device, "unit": unit, "count": len(samples)}
                if topic == "Sono":
                    states = defaultdict(list)
                    asleep = []
                    for begin, stop, data in samples:
                        state = data["attributes"].get("value", "")
                        states[state].append((begin, stop))
                        if state in {
                            "HKCategoryValueSleepAnalysisAsleep",
                            "HKCategoryValueSleepAnalysisAsleepUnspecified",
                            "HKCategoryValueSleepAnalysisAsleepCore",
                            "HKCategoryValueSleepAnalysisAsleepDeep",
                            "HKCategoryValueSleepAnalysisAsleepREM",
                        }:
                            asleep.append((begin, stop))
                    group["hours_by_state"] = {state: _union(intervals) / 3600 for state, intervals in states.items()}
                    group["recorded_asleep_hours"] = _union(asleep) / 3600
                else:
                    boundary = any(
                        _date(data["attributes"]["startDate"]) < start or _date(data["attributes"]["endDate"]) > end
                        for _, _, data in samples
                    )
                    group["boundary"] = boundary
                    numeric = [
                        (begin, stop, data["normalized"]["value"])
                        for begin, stop, data in samples
                        if data["normalized"].get("value") is not None
                    ]
                    if numeric:
                        values = [value for _, _, value in numeric]
                        group.update(
                            min=min(values),
                            max=max(values),
                            latest=numeric[-1][2],
                            latest_at=numeric[-1][0].isoformat(),
                        )
                        # Same-time samples count as ambiguous too, even if zero duration.
                        overlap = False
                        previous_end = None
                        previous_start = None
                        for begin, stop, _ in sorted(numeric):
                            if previous_end is not None and (begin < previous_end or begin == previous_start):
                                overlap = True
                            previous_end = max(previous_end, stop) if previous_end is not None else stop
                            previous_start = begin
                        group["overlap"] = overlap
                        if topic in {"Passos", "Água registrada", "Energia ativa"} and not overlap and not boundary:
                            group["sum"] = sum(values)
                output.append(group)
            return {"topic": topic, "groups": output}

    @staticmethod
    def format_summary(result):
        topic = result["topic"]
        if topic == "Treinos":
            return (
                f"Treinos no período: {result['groups']} grupos / {result['variants']} variantes.\n"
                f"Grupos conflitantes: {result['conflicts']}. Sem conflito: {result['unambiguous']}.\n"
                "Variantes conflitantes não são somadas; fontes/treinos sobrepostos não têm total combinado."
            )
        lines = [f"{topic} — dados registrados, separados por fonte e dispositivo."]
        if not result["groups"]:
            lines.append("Sem amostras registradas nesse período.")
        for group in result["groups"]:
            lines.append(f"\nFonte: {group['source']} | {group['count']} amostras | {group['unit']}")
            if group["device"]:
                lines.append(f"Dispositivo: {group['device']}")
            if topic == "Sono":
                lines.append(f"Sono registrado (união dos intervalos): {group['recorded_asleep_hours']:.2f} h")
                lines.extend(f"{state}: {hours:.2f} h" for state, hours in group["hours_by_state"].items())
                lines.append("Categorias podem se sobrepor; não some os estados. InBed não é tempo dormindo.")
            elif "latest" in group:
                lines.append(
                    f"Último: {group['latest']} {group['unit']} em {group['latest_at']}\n"
                    f"Mínimo/máximo registrados: {group['min']} / {group['max']} {group['unit']}"
                )
                if "sum" in group:
                    lines.append(f"Total desta fonte, sem sobreposição detectada: {group['sum']} {group['unit']}")
                if group.get("boundary"):
                    lines.append("Há intervalo atravessando um limite do período: total omitido.")
                if group["overlap"]:
                    lines.append("Amostras sobrepostas ou mesmo início: total omitido.")
        lines.append(
            "\nSem estimativa de dados ausentes, comparação clínica ou diagnóstico. Fontes não são somadas entre si."
        )
        return "\n".join(lines)

