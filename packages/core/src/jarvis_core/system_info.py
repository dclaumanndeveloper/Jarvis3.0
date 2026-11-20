"""Read-only local diagnostics: CPU, memory, disk and a privacy-safe system summary.

Standard library only. Nothing is measured at import or startup; each query reads the
operating system counters once and returns plain numbers. No hostname, user name,
path, serial number or network address is ever read into a result.
"""

import math
import os
import platform
import shutil
import sys
import time
from pathlib import Path

KINDS = ("cpu", "memory", "disk", "system", "alerts")
# Fixed limits, as in Jarvis 2.0 (CPU and RAM 85%); disk is new. No setting, nothing persisted.
LIMITS = {"cpu": 85.0, "memory": 85.0, "disk": 90.0}
LABELS = {"cpu": "processador", "memory": "memória", "disk": "disco"}
SAMPLE_INTERVAL = 0.25
_GIB = 1024**3
_UNAVAILABLE = "Diagnóstico de {} indisponível neste sistema operacional."
_FAILED = "Não foi possível ler {} neste computador."


class SystemInfoError(ValueError):
    """A short Portuguese message that is safe to show in the conversation."""


def _counter(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise SystemInfoError("Leitura inválida do contador do sistema.")
    return value


def parse_proc_stat(text):
    """Return cumulative ``(idle, total)`` jiffies from the aggregate ``cpu`` line."""
    for line in str(text).splitlines():
        parts = line.split()
        if parts and parts[0] == "cpu":
            try:
                fields = [int(item) for item in parts[1:]]
            except ValueError:
                raise SystemInfoError("Leitura inválida do contador do sistema.") from None
            if len(fields) < 4:
                raise SystemInfoError("Leitura inválida do contador do sistema.")
            fields = [_counter(item) for item in fields]
            # user nice system idle iowait irq softirq steal; guest time is already in user.
            counted = (fields + [0] * 8)[:8]
            return counted[3] + counted[4], sum(counted)
    raise SystemInfoError("Leitura inválida do contador do sistema.")


def parse_meminfo(text):
    """Return ``(total, available)`` bytes from ``MemTotal`` and ``MemAvailable``."""
    found = {}
    for line in str(text).splitlines():
        key, _, rest = line.partition(":")
        if key in {"MemTotal", "MemAvailable"}:
            parts = rest.split()
            if len(parts) != 2 or parts[1] != "kB" or not parts[0].isdigit():
                raise SystemInfoError("Leitura inválida da memória do sistema.")
            found[key] = int(parts[0]) * 1024
    if len(found) != 2:
        raise SystemInfoError("Leitura inválida da memória do sistema.")
    return found["MemTotal"], found["MemAvailable"]


def _linux_cpu():
    with open("/proc/stat", encoding="ascii") as handle:
        return parse_proc_stat(handle.read(65536))


def _linux_memory():
    with open("/proc/meminfo", encoding="ascii") as handle:
        return parse_meminfo(handle.read(65536))


def _windows_cpu():
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    function = kernel32.GetSystemTimes
    function.argtypes = [ctypes.POINTER(wintypes.FILETIME)] * 3
    function.restype = wintypes.BOOL
    idle, kernel, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
    if not function(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        raise SystemInfoError(_FAILED.format("o processador"))

    def value(stamp):
        return (stamp.dwHighDateTime << 32) | stamp.dwLowDateTime

    # Kernel time already includes idle time, so total is kernel + user.
    return value(idle), value(kernel) + value(user)


def _windows_memory():
    import ctypes
    from ctypes import wintypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("dwLength", wintypes.DWORD),
            ("dwMemoryLoad", wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    function = kernel32.GlobalMemoryStatusEx
    function.argtypes = [ctypes.POINTER(MemoryStatus)]
    function.restype = wintypes.BOOL
    status = MemoryStatus()
    status.dwLength = ctypes.sizeof(MemoryStatus)
    if not function(ctypes.byref(status)):
        raise SystemInfoError(_FAILED.format("a memória"))
    return status.ullTotalPhys, status.ullAvailPhys


def _default_readers():
    if sys.platform.startswith("linux"):
        return _linux_cpu, _linux_memory
    if sys.platform == "win32":
        return _windows_cpu, _windows_memory
    return None, None


def _platform_facts():
    return platform.system(), platform.release(), platform.machine()


def _disk_usage():
    # Volume root only; nothing is listed and no path reaches the result.
    return shutil.disk_usage(Path.home().anchor or os.sep)


def _percent(part, whole):
    value = part / whole * 100
    if not math.isfinite(value) or not 0 <= value <= 100:
        raise SystemInfoError("Leitura fora da faixa esperada.")
    return round(value, 1)


class SystemInfo:
    """Injectable read-only readers; each public method performs one local query."""

    def __init__(
        self,
        *,
        cpu_reader=None,
        memory_reader=None,
        disk_reader=None,
        platform_reader=None,
        core_count=None,
        sleep=time.sleep,
        interval=SAMPLE_INTERVAL,
    ):
        default_cpu, default_memory = _default_readers()
        self._cpu_reader = cpu_reader or default_cpu
        self._memory_reader = memory_reader or default_memory
        self._disk_reader = disk_reader or _disk_usage
        self._platform_reader = platform_reader or _platform_facts
        self._core_count = core_count or os.cpu_count
        self._sleep, self._interval = sleep, interval

    @staticmethod
    def _read(label, function):
        try:
            return function()
        except SystemInfoError:
            raise
        except Exception:  # noqa: BLE001 - native details must not reach the conversation
            raise SystemInfoError(_FAILED.format(label)) from None

    def _cores(self):
        cores = self._read("o processador", self._core_count)
        if isinstance(cores, bool) or not isinstance(cores, int) or cores < 1:
            raise SystemInfoError(_FAILED.format("o processador"))
        return cores

    def cpu(self):
        if self._cpu_reader is None:
            raise SystemInfoError(_UNAVAILABLE.format("processador"))
        first = self._read("o processador", self._cpu_reader)
        self._sleep(self._interval)
        second = self._read("o processador", self._cpu_reader)
        try:
            (idle_a, total_a), (idle_b, total_b) = first, second
            idle, total = _counter(idle_b) - _counter(idle_a), _counter(total_b) - _counter(total_a)
        except (TypeError, ValueError):
            raise SystemInfoError("Leitura inválida do contador do sistema.") from None
        if total < 0 or idle < 0 or idle > total:
            raise SystemInfoError("Leitura fora da faixa esperada.")
        percent = 0.0 if total == 0 else _percent(total - idle, total)
        return {"percent": percent, "logical_cores": self._cores()}

    def memory(self):
        if self._memory_reader is None:
            raise SystemInfoError(_UNAVAILABLE.format("memória"))
        reading = self._read("a memória", self._memory_reader)
        try:
            total, available = (_counter(item) for item in reading)
        except (TypeError, ValueError):
            raise SystemInfoError("Leitura inválida da memória do sistema.") from None
        if total <= 0 or available > total:
            raise SystemInfoError("Leitura fora da faixa esperada.")
        return {
            "total": total,
            "used": total - available,
            "percent": _percent(total - available, total),
        }

    def disk(self):
        reading = self._read("o disco", self._disk_reader)
        try:
            total, free = _counter(reading[0]), _counter(reading[2])
        except (TypeError, ValueError, IndexError):
            raise SystemInfoError("Leitura inválida do disco.") from None
        if total <= 0 or free > total:
            raise SystemInfoError("Leitura fora da faixa esperada.")
        return {"total": total, "free": free, "percent": _percent(total - free, total)}

    def system(self):
        """OS, architecture, cores, total memory and free disk; no identifying data."""
        name, release, machine = self._read("o sistema", self._platform_reader)
        return {
            "os": " ".join(part for part in (str(name), str(release)) if part)[:80],
            "architecture": str(machine)[:40],
            "logical_cores": self._cores(),
            # Memory is optional only where no reader exists (for example macOS).
            "memory_total": None if self._memory_reader is None else self.memory()["total"],
            "disk_free": self.disk()["free"],
        }

    def alerts(self):
        """One on-demand check of CPU, memory and disk against fixed limits.

        Nothing runs in the background. A resource that cannot be read is reported as
        unavailable; CPU only alerts when a second sample, taken right after, is also over
        the limit, so a momentary spike is not an alert.
        """
        items = []
        for kind in ("cpu", "memory", "disk"):
            limit = LIMITS[kind]
            try:
                percent = getattr(self, kind)()["percent"]
                if kind == "cpu" and percent >= limit:
                    percent = self.cpu()["percent"]
            except SystemInfoError:
                items.append({"kind": kind, "percent": None, "limit": limit, "state": "unavailable"})
                continue
            state = "alert" if percent >= limit else "ok"
            items.append({"kind": kind, "percent": percent, "limit": limit, "state": state})
        if all(item["state"] == "unavailable" for item in items):
            raise SystemInfoError(_FAILED.format("os recursos"))
        return {"items": items, "alerts": sum(item["state"] == "alert" for item in items)}

    def report(self, kind):
        if kind not in KINDS:
            raise SystemInfoError("Consulta de diagnóstico desconhecida.")
        return getattr(self, kind)()


def _gib(value):
    return f"{value / _GIB:.1f}".replace(".", ",")


def _alerts_text(data):
    def show(item):
        return f"{LABELS[item['kind']]} {round(item['percent'])}% (limite {round(item['limit'])}%)"

    items = data["items"]
    alerting = [show(item) for item in items if item["state"] == "alert"]
    normal = [show(item) for item in items if item["state"] == "ok"]
    missing = [LABELS[item["kind"]] for item in items if item["state"] == "unavailable"]
    if alerting:
        count = len(alerting)
        text = f"{count} {'alerta' if count == 1 else 'alertas'}: " + "; ".join(alerting) + "."
    else:
        text = "nenhum alerta."
    if normal:
        text += " Dentro do limite: " + "; ".join(normal) + "."
    if missing:
        text += " Sem leitura: " + ", ".join(missing) + "."
    return text + " Amostra única agora; nada é monitorado em segundo plano."


def format_report(kind, data):
    """Portuguese conversation text for one :meth:`SystemInfo.report` result."""
    prefix = "Consulta local, sem alterações: "
    if kind == "cpu":
        cores = data["logical_cores"]
        return (
            f"{prefix}processador em {round(data['percent'])}% de uso, "
            f"{cores} {'núcleo lógico' if cores == 1 else 'núcleos lógicos'}."
        )
    if kind == "memory":
        return (
            f"{prefix}memória em {round(data['percent'])}% de uso, "
            f"{_gib(data['used'])} GiB de {_gib(data['total'])} GiB."
        )
    if kind == "disk":
        return (
            f"{prefix}disco do sistema em {round(data['percent'])}% de uso, "
            f"{_gib(data['free'])} GiB livres de {_gib(data['total'])} GiB."
        )
    if kind == "system":
        cores = data["logical_cores"]
        parts = [
            f"{data['os']} ({data['architecture']})",
            f"{cores} {'núcleo lógico' if cores == 1 else 'núcleos lógicos'}",
        ]
        if data["memory_total"] is not None:
            parts.append(f"{_gib(data['memory_total'])} GiB de memória")
        parts.append(f"{_gib(data['disk_free'])} GiB livres no disco do sistema")
        return prefix + ", ".join(parts) + "."
    if kind == "alerts":
        return prefix + _alerts_text(data)
    raise ValueError("Consulta de diagnóstico desconhecida.")
