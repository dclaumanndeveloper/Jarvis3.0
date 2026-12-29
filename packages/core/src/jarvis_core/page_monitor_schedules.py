"""Finite, session-armed consent for page reads; durable claims precede network."""

import json
import math
import re
import secrets
import time
from copy import deepcopy
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event, Thread

from .receipts import EffectState, ExecutionReceipt
from .web_research import digest

STATES = {"scheduled", "running", "completed", "stopped", "missed", "uncertain"}


class PageMonitorSchedules:
    def __init__(self, owner, clock=time.time):
        self.owner, self.clock = owner, clock
        self.path = owner.path.with_name("page-monitor-schedules.json")
        self.armed = {}  # Session-only seals; never recovered from disk or backup.
        self.error = None
        self.recover()

    def read(self):
        if self.path.is_symlink():
            raise ValueError("Programação inválida; original preservado.")
        if not self.path.exists():
            return {"version": 1, "schedules": {}, "alerts": {}}
        with self.path.open("rb") as stream:
            raw = stream.read(262145)
        if len(raw) > 262144:
            raise ValueError("Programação excede 256 KiB.")
        data = json.loads(raw)
        if (
            not isinstance(data, dict)
            or set(data) != {"version", "schedules", "alerts"}
            or type(data["version"]) is not int
            or data["version"] != 1
            or not isinstance(data["schedules"], dict)
            or len(data["schedules"]) > 10
            or not isinstance(data["alerts"], dict)
            or len(data["alerts"]) > 100
        ):
            raise ValueError("Formato de programação inválido.")
        for key, item in data["schedules"].items():
            if (
                not isinstance(key, str)
                or not re.fullmatch(r"[0-9a-f]{32}", key)
                or not isinstance(item, dict)
                or set(item)
                != {
                    "id",
                    "monitor_hash",
                    "research_hash",
                    "interval",
                    "remaining",
                    "due",
                    "state",
                    "last_hash",
                    "last_checked",
                }
                or item["state"] not in STATES
                or not isinstance(item["id"], str)
                or not re.fullmatch(r"[0-9a-f]{32}", item["id"])
                or any(
                    not isinstance(item[k], str) or not re.fullmatch(r"[0-9a-f]{64}", item[k])
                    for k in ("monitor_hash", "research_hash")
                )
                or type(item["interval"]) is not int
                or not 15 <= item["interval"] <= 1440
                or type(item["remaining"]) is not int
                or not 0 <= item["remaining"] <= 24
                or any(
                    type(item[k]) not in (int, float) or not math.isfinite(item[k]) or item[k] < 0
                    for k in ("due", "last_checked")
                )
                or not isinstance(item["last_hash"], str)
                or (item["last_hash"] and not re.fullmatch(r"[0-9a-f]{64}", item["last_hash"]))
            ):
                raise ValueError("Autorização de programação inválida.")
        for key, item in data["alerts"].items():
            if (
                not isinstance(key, str)
                or not re.fullmatch(r"[0-9a-f]{32}", key)
                or not isinstance(item, dict)
                or set(item) != {"id", "title", "body", "kind"}
                or item["id"] != key
                or item["kind"] != "page_monitor"
                or any(
                    not isinstance(item[k], str) or len(item[k]) > limit
                    for k, limit in (("title", 200), ("body", 1000))
                )
            ):
                raise ValueError("Alerta de programação inválido.")
        return data

    def write(self, data, expected):
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        if len(raw) > 262144:
            raise ValueError("Programação excede o limite.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(
                dir=self.path.parent, prefix=".page-schedules-", suffix=".tmp", delete=False
            ) as stream:
                temporary = Path(stream.name)
                stream.write(raw)
            if self.path.is_symlink() or digest(self.read()) != expected:
                raise ValueError("Programação alterada durante gravação.")
            temporary.replace(self.path)
            if self.read() != data:
                raise ValueError("Gravação de programação não confirmada.")
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def receipt(self, state, message):
        self.owner._receipts.append(
            ("Monitoramento programado", ExecutionReceipt(state, message, {}))
        )

    def recover(self, *, resume=True):
        self.armed.clear()
        try:
            data = self.read()
            expected, changed = digest(data), False
            now = self.clock()
            for key, item in data["schedules"].items():
                if item["state"] == "running":
                    item["state"] = "uncertain"
                    changed = True
                    self.receipt(
                        EffectState.UNCERTAIN,
                        "Leitura interrompida; confira caixa/histórico. Sem reenvio.",
                    )
                elif item["state"] == "scheduled" and resume and item["remaining"] > 0:
                    if item["due"] < now:
                        item["due"] = now
                        changed = True
                    self.armed[key] = digest(item)
                    self.receipt(
                        EffectState.CONFIRMED,
                        "Programação retomada após reinício; leituras restantes preservadas.",
                    )
                elif item["state"] == "scheduled":
                    item["state"] = "stopped"
                    changed = True
                    self.receipt(
                        EffectState.FAILED,
                        "Programação interrompida; confira caixa/histórico. Sem reenvio.",
                    )
            if changed:
                self.write(data, expected)
            self.error = None
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            self.error = "Programação indisponível; arquivo preservado, sem leituras autorizadas."

    def snapshot(self):
        try:
            data = self.read()
            return {
                "items": {
                    key: {**deepcopy(item), "armed": key in self.armed}
                    for key, item in data["schedules"].items()
                },
                "alert_count": len(data["alerts"]),
                "error": self.error,
            }
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            return {
                "items": {},
                "alert_count": 0,
                "error": "Arquivo de programação inválido; sem execução.",
            }

    def alerts(self):
        with self.owner._lock:
            try:
                return list(deepcopy(self.read()["alerts"]).values())
            except (OSError, ValueError, TypeError, KeyError, RecursionError):
                return []  # Keep the rest of the inbox available.

    def prepare(self, action, parameters, monitor):
        data = self.read()
        value = {"schedule_hash": digest(data)}
        if action == "schedule":
            interval, count = parameters.get("interval"), parameters.get("count")
            if (
                not monitor["enabled"]
                or monitor["baseline"] is None
                or not self.owner.research.settings()["enabled"]
                or type(interval) is not int
                or not 15 <= interval <= 1440
                or type(count) is not int
                or not 1 <= count <= 24
                or len(data["alerts"]) >= 100
            ):
                raise ValueError(
                    "Exige referência/pesquisa ativas, 15–1440 min, 1–24 leituras e caixa livre."
                )
            value.update(
                interval=interval, count=count, research_hash=digest(self.owner.research.settings())
            )
        elif monitor["id"] not in data["schedules"]:
            raise ValueError("Nenhuma programação para parar.")
        return value

    def validate(self, value):
        if value["schedule_hash"] != digest(self.read()):
            raise ValueError("Programação/alertas mudaram; revise novamente.")

    def apply(self, value):
        self.validate(value)
        if value["action"] == "clear_alerts":
            data = self.read()
            data["alerts"] = {}
            self.write(data, value["schedule_hash"])
            return
        data, key = self.read(), value["monitor"]["id"]
        if value["action"] == "schedule":
            data["schedules"][key] = {
                "id": secrets.token_hex(16),
                "monitor_hash": digest(value["monitor"]),
                "research_hash": value["research_hash"],
                "interval": value["interval"],
                "remaining": value["count"],
                "due": self.clock() + value["interval"] * 60,
                "state": "scheduled",
                "last_hash": "",
                "last_checked": 0,
            }
        else:
            data["schedules"][key]["state"] = "stopped"
        self.armed.pop(key, None)
        self.write(data, value["schedule_hash"])
        self.error = None
        if value["action"] == "schedule":
            self.armed[key] = digest(data["schedules"][key])

    def invalidate(self, key):
        # No disk dependency can allow an old consent after a local mutation.
        self.armed.pop(key, None)
        try:
            data = self.read()
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            self.armed.clear()
            self.error = "Arquivo de programação inválido; nenhuma sequência autorizada."
            return
        if key in data["schedules"]:
            expected = digest(data)
            del data["schedules"][key]
            self.write(data, expected)

    def tick(self):
        owner = self.owner
        with owner._lock:
            if owner._closed or self.error or not self.armed or len(owner._receipts) >= 20:
                return
            try:
                data, now = self.read(), self.clock()
                for key in sorted(self.armed):
                    item = data["schedules"].get(key)
                    if item is not None and item["state"] == "running":
                        continue
                    if item is None or item["state"] != "scheduled":
                        self.armed.pop(key, None)
                        continue
                    monitors = owner.read()
                    monitor = monitors["monitors"].get(key)
                    valid = (
                        monitor is not None
                        and monitor["enabled"]
                        and digest(monitor) == item["monitor_hash"]
                        and owner.research.settings()["enabled"]
                        and digest(owner.research.settings()) == item["research_hash"]
                        and digest(item) == self.armed[key]
                    )
                    if valid and now < item["due"]:
                        continue
                    expected = digest(data)
                    if not valid or now - item["due"] > 60 or len(data["alerts"]) >= 100:
                        item["state"] = "missed" if valid and now - item["due"] > 60 else "stopped"
                        self.armed.pop(key, None)
                        self.write(data, expected)
                        self.receipt(
                            EffectState.FAILED,
                            "Programação suspensa: atraso, alteração ou caixa cheia. Revise.",
                        )
                        return
                    owner._expire()
                    if owner._busy or owner._drafts:
                        continue
                    if item["remaining"] < 1:
                        raise ValueError("Autorização esgotada.")
                    item["state"], item["remaining"] = "running", item["remaining"] - 1
                    self.write(data, expected)  # Claim durably before any worker can send.
                    self.armed[key] = digest(item)
                    value = {
                        "action": "check",
                        "monitor": deepcopy(monitor),
                        "state_hash": digest(monitors),
                        "research_hash": item["research_hash"],
                        "schedule_id": item["id"],
                    }
                    owner._busy, owner._cancel = True, Event()
                    owner._state = {
                        "state": "running",
                        "message": "Verificação programada autorizada em andamento.",
                    }
                    owner._thread = Thread(
                        target=owner._work,
                        args=(value, owner._cancel),
                        daemon=True,
                        name="jarvis-page-schedule",
                    )
                    try:
                        owner._thread.start()
                    except Exception:
                        owner._busy = False
                        raise
                    self.receipt(
                        EffectState.DISPATCHED,
                        "Leitura programada reservada e iniciada; referência não será alterada.",
                    )
                    return
            except (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError):
                self.armed.clear()
                self.error = "Programação interrompida; confira arquivo/auditoria antes de renovar."
                self.receipt(
                    EffectState.UNCERTAIN,
                    "Reserva/início não confirmado; nenhuma repetição automática.",
                )

    def finish(self, value, candidate=None):
        key = value["monitor"]["id"]
        try:
            data = self.read()
            expected, item = digest(data), data["schedules"][key]
            if (
                item["id"] != value["schedule_id"]
                or item["state"] != "running"
                or self.armed.get(key) != digest(item)
            ):
                raise ValueError("Reserva mudou.")
            if candidate is None:
                item["state"] = "uncertain"
                self.armed.pop(key, None)
            else:
                current = candidate["current"]
                changed = candidate["comparison"]["kind"] in {"changed", "extractor_changed"}
                if changed:
                    identifier = digest(
                        [key, value["monitor"]["baseline"]["sha256"], current["sha256"]]
                    )[:32]
                    if identifier not in data["alerts"] and len(data["alerts"]) >= 100:
                        raise ValueError("Caixa cheia.")
                    data["alerts"][identifier] = {
                        "id": identifier,
                        "kind": "page_monitor",
                        "title": "Mudança de página: " + value["monitor"]["title"],
                        "body": "Texto/metadados diferem. Consulte Pesquisa → Monitorar páginas. "
                        + "Leitura: "
                        + current["checked_at"]
                        + ". Hash: "
                        + current["sha256"]
                        + ". A referência não foi alterada; texto temporário pode expirar.",
                    }
                item["last_hash"], item["last_checked"] = current["sha256"], self.clock()
                item["state"] = "scheduled" if item["remaining"] else "completed"
                item["due"] = self.clock() + item["interval"] * 60
                if not item["remaining"]:
                    self.armed.pop(key, None)
            self.write(data, expected)
            if item["state"] == "scheduled":
                self.armed[key] = digest(item)
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            self.armed.clear()
            self.error = (
                "Resultado não persistido; confira caixa/auditoria. Sem reenvio automático."
            )
            self.receipt(EffectState.UNCERTAIN, self.error)
