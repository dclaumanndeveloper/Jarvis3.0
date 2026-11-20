import getpass
import socket
import sys
import unittest
from pathlib import Path

from jarvis_core.agenda import LocalAgenda, wall_stamp
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.conversation_commands import ConversationCommands
from jarvis_core.local_api import LocalApiServer
from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.productivity import ProductivityHub
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from jarvis_core.system_info import (
    SystemInfo,
    format_report,
    parse_meminfo,
    parse_proc_stat,
)
from jarvis_core.tasks import LocalTaskExecutor
from regression_helpers import OfflineCase

GIB = 1024**3


def cpu_info(first, second, **extra):
    samples = iter((first, second))
    return SystemInfo(
        cpu_reader=lambda: next(samples), core_count=lambda: 8, sleep=lambda _: None, **extra
    )


class SystemInfoTests(unittest.TestCase):
    def test_cpu_from_two_samples(self):
        data = cpu_info((100, 1000), (175, 1100)).cpu()
        self.assertEqual(data, {"percent": 25.0, "logical_cores": 8})

    def test_cpu_zero_delta_is_idle_and_bad_counters_fail(self):
        self.assertEqual(cpu_info((5, 10), (5, 10)).cpu()["percent"], 0.0)
        for first, second in (
            ((100, 1000), (90, 1100)),  # idle regressed
            ((100, 1000), (100, 900)),  # total regressed
            ((100, 1000), (400, 1100)),  # idle grew more than total
            ((-1, 10), (5, 20)),
            (("a", 1), (5, 20)),
            ((1,), (5, 20)),
        ):
            with self.assertRaises(ValueError, msg=(first, second)):
                cpu_info(first, second).cpu()

    def test_cpu_unavailable_reader_and_native_errors_are_short_portuguese(self):
        with self.assertRaisesRegex(ValueError, "indisponível"):
            info = SystemInfo()
            info._cpu_reader = None
            info.cpu()

        def broken():
            raise OSError("/proc/secret: permission denied")

        with self.assertRaises(ValueError) as caught:
            SystemInfo(cpu_reader=broken, sleep=lambda _: None).cpu()
        self.assertNotIn("secret", str(caught.exception))
        self.assertNotIsInstance(caught.exception, OSError)

    def test_memory_and_disk_with_fake_readers(self):
        info = SystemInfo(
            memory_reader=lambda: (16 * GIB, 4 * GIB),
            disk_reader=lambda: (500 * GIB, 300 * GIB, 200 * GIB),
        )
        self.assertEqual(info.memory(), {"total": 16 * GIB, "used": 12 * GIB, "percent": 75.0})
        self.assertEqual(info.disk(), {"total": 500 * GIB, "free": 200 * GIB, "percent": 60.0})
        for reader in (lambda: (0, 0), lambda: (10, 11), lambda: (10, -1), lambda: (10,)):
            with self.assertRaises(ValueError):
                SystemInfo(memory_reader=reader).memory()
        for reader in (lambda: (0, 0, 0), lambda: (10, 0, 11), lambda: (10, 0)):
            with self.assertRaises(ValueError):
                SystemInfo(disk_reader=reader).disk()

    def test_proc_parsers(self):
        text = "cpu  10 0 20 70 5 0 0 0 99 0\ncpu0 1 1 1 1 1 1 1 1\n"
        self.assertEqual(parse_proc_stat(text), (75, 105))
        self.assertEqual(parse_proc_stat("cpu 1 2 3 4"), (4, 10))
        for bad in ("", "cpu0 1 2 3 4", "cpu 1 2 3", "cpu a b c d", "cpu 1 2 3 -4"):
            with self.assertRaises(ValueError, msg=bad):
                parse_proc_stat(bad)
        meminfo = "MemTotal:       16000 kB\nMemFree: 1 kB\nMemAvailable:    4000 kB\n"
        self.assertEqual(parse_meminfo(meminfo), (16000 * 1024, 4000 * 1024))
        for bad in (
            "",
            "MemTotal: 10 kB\n",
            "MemTotal: x kB\nMemAvailable: 1 kB",
            "MemTotal: 10 MB\nMemAvailable: 1 kB",
            "MemTotal: 10\nMemAvailable: 1 kB",
        ):
            with self.assertRaises(ValueError, msg=bad):
                parse_meminfo(bad)

    def test_formatting_in_portuguese(self):
        self.assertEqual(
            format_report("cpu", {"percent": 12.3, "logical_cores": 8}),
            "Consulta local, sem alterações: processador em 12% de uso, 8 núcleos lógicos.",
        )
        self.assertIn("1 núcleo lógico.", format_report("cpu", {"percent": 0, "logical_cores": 1}))
        self.assertIn(
            "memória em 75% de uso, 12,0 GiB de 16,0 GiB.",
            format_report("memory", {"percent": 75, "used": 12 * GIB, "total": 16 * GIB}),
        )
        self.assertIn(
            "200,5 GiB livres de 500,0 GiB",
            format_report("disk", {"percent": 60, "free": int(200.5 * GIB), "total": 500 * GIB}),
        )
        with self.assertRaises(ValueError):
            format_report("outro", {})

    def test_system_summary_is_private_and_tolerates_missing_memory_reader(self):
        info = SystemInfo(
            platform_reader=lambda: ("Linux", "6.1", "x86_64"),
            memory_reader=lambda: (8 * GIB, 4 * GIB),
            disk_reader=lambda: (100 * GIB, 50 * GIB, 50 * GIB),
            core_count=lambda: 4,
        )
        data = info.system()
        self.assertEqual(data["os"], "Linux 6.1")
        text = format_report("system", data)
        self.assertIn("4 núcleos lógicos, 8,0 GiB de memória, 50,0 GiB livres", text)
        info._memory_reader = None
        self.assertNotIn("de memória", format_report("system", info.system()))
        real = format_report("system", SystemInfo().system())
        for secret in (socket.gethostname(), getpass.getuser(), str(Path.home())):
            if len(secret) > 3:
                self.assertNotIn(secret, real)
        with self.assertRaises(ValueError):
            SystemInfo().report("hostname")

    @unittest.skipUnless(
        sys.platform.startswith("linux") or sys.platform == "win32", "leitores reais: Linux/Windows"
    )
    def test_real_readers_smoke(self):
        info = SystemInfo()
        self.assertTrue(0 <= info.cpu()["percent"] <= 100)
        memory, disk = info.memory(), info.disk()
        self.assertGreater(memory["total"], 0)
        self.assertGreater(disk["total"], 0)
        self.assertGreaterEqual(info.cpu()["logical_cores"], 1)


def resources(cpu=(), memory=(100, 50), disk=(100, 0, 48), **extra):
    """SystemInfo with fake readers; ``cpu`` lists cumulative (idle, total) counters in order.

    ``None`` removes a reader (the constructor would otherwise fall back to the real one).
    """
    samples = iter(cpu)
    info = SystemInfo(
        cpu_reader=samples.__next__ if cpu else (lambda: (0, 0)),
        memory_reader=lambda: memory,
        disk_reader=lambda: disk,
        core_count=lambda: 4,
        sleep=lambda _: None,
        **extra,
    )
    if not cpu:
        info._cpu_reader = None
    if memory is None:
        info._memory_reader = None
    if disk is None:
        info._disk_reader = lambda: (_ for _ in ()).throw(OSError("sem disco"))
    return info


def states(data):
    return {item["kind"]: (item["state"], item["percent"]) for item in data["items"]}


class AlertTests(unittest.TestCase):
    def test_everything_below_the_limits_is_not_an_alert(self):
        data = resources(cpu=[(0, 0), (75, 100)]).alerts()
        self.assertEqual(data["alerts"], 0)
        self.assertEqual(
            states(data), {"cpu": ("ok", 25.0), "memory": ("ok", 50.0), "disk": ("ok", 52.0)}
        )

    def test_the_limit_itself_is_an_alert_and_just_below_is_not(self):
        at_limit = resources(cpu=[(0, 0), (15, 100), (15, 100), (30, 200)], memory=(100, 15), disk=(100, 0, 10))
        data = at_limit.alerts()
        self.assertEqual(
            states(data), {"cpu": ("alert", 85.0), "memory": ("alert", 85.0), "disk": ("alert", 90.0)}
        )
        self.assertEqual(data["alerts"], 3)
        below = resources(cpu=[(0, 0), (16, 100)], memory=(100, 16), disk=(100, 0, 11)).alerts()
        self.assertEqual(below["alerts"], 0)
        self.assertEqual(states(below)["cpu"], ("ok", 84.0))

    def test_a_momentary_cpu_spike_is_discarded_by_the_second_sample(self):
        spike = resources(cpu=[(0, 0), (10, 100), (10, 100), (90, 200)])
        self.assertEqual(states(spike.alerts())["cpu"], ("ok", 20.0))

    def test_sustained_cpu_reports_the_confirming_sample(self):
        busy = resources(cpu=[(0, 0), (10, 100), (10, 100), (15, 200)])
        data = busy.alerts()
        self.assertEqual(states(data)["cpu"], ("alert", 95.0))
        self.assertEqual(data["alerts"], 1)

    def test_a_resource_without_a_reader_is_unavailable_and_the_rest_still_answer(self):
        data = resources(cpu=[(0, 0), (75, 100)], memory=None).alerts()
        self.assertEqual(states(data)["memory"], ("unavailable", None))
        self.assertEqual(states(data)["cpu"], ("ok", 25.0))
        self.assertEqual(data["alerts"], 0)

        partial = resources(cpu=[(0, 0), (75, 100)], disk=None).alerts()
        self.assertEqual(states(partial)["disk"], ("unavailable", None))

    def test_no_reading_at_all_is_a_short_error_without_native_details(self):
        none_available = resources(memory=None, disk=None)
        with self.assertRaises(ValueError) as caught:
            none_available.alerts()
        self.assertNotIn("sem disco", str(caught.exception))

    def test_an_invalid_counter_is_unavailable_not_a_false_alert(self):
        data = resources(cpu=[(0, 0), (10, 100)], memory=(100, 200)).alerts()
        self.assertEqual(states(data)["memory"], ("unavailable", None))

    def test_the_text_separates_alerts_from_normal_and_missing_resources(self):
        data = resources(cpu=[(0, 0), (75, 100)], memory=(100, 5), disk=None).alerts()
        text = format_report("alerts", data)
        self.assertEqual(
            text,
            "Consulta local, sem alterações: 1 alerta: memória 95% (limite 85%). "
            "Dentro do limite: processador 25% (limite 85%). Sem leitura: disco. "
            "Amostra única agora; nada é monitorado em segundo plano.",
        )
        calm = format_report("alerts", resources(cpu=[(0, 0), (75, 100)]).alerts())
        self.assertIn("nenhum alerta.", calm)
        self.assertIn("disco 52% (limite 90%)", calm)

    def test_building_the_reader_measures_nothing(self):
        calls = []
        info = SystemInfo(
            cpu_reader=lambda: calls.append("cpu") or (0, 0),
            memory_reader=lambda: calls.append("memory") or (1, 1),
            disk_reader=lambda: calls.append("disk") or (1, 0, 1),
        )
        self.assertEqual(calls, [])
        self.assertIsNotNone(info)


class SystemConversationTests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.registry = CapabilityRegistry()
        for name in ("notes", "tasks", "agenda", "commands", "system_info"):
            self.registry.publish(CapabilityStatus(name, CapabilityState.READY))
        self.now = [wall_stamp("2030-01-02T01:00", "UTC")]
        self.notes, self.tasks = (
            LocalNoteExecutor(self.root / "notes"),
            LocalTaskExecutor(self.root / "tasks"),
        )
        self.agenda = LocalAgenda(
            self.root, ProductivityHub(self.root, self.tasks), clock=lambda: self.now[0]
        )
        self.info = SystemInfo(
            cpu_reader=iter([(0, 0), (88, 100)]).__next__,
            memory_reader=lambda: (16 * GIB, 8 * GIB),
            disk_reader=lambda: (100 * GIB, 40 * GIB, 60 * GIB),
            platform_reader=lambda: ("Linux", "6.1", "x86_64"),
            core_count=lambda: 8,
            sleep=lambda _: None,
        )
        self.commands = self.build(self.info)

    def build(self, system):
        return ConversationCommands(
            self.root,
            self.registry,
            self.notes,
            self.tasks,
            self.agenda,
            clock=lambda: self.now[0],
            system=system,
        )

    def test_recognition_is_exact_not_topical(self):
        for text in (
            "uso de cpu",
            "Uso do processador.",
            "Jarvis, por favor uso de memória",
            "uso da memoria",
            "memória RAM?",
            "espaço livre em disco",
            "informacoes do sistema",
            "status do sistema!",
            "alertas do sistema",
            "Alertas de CPU e RAM?",
            "alertas de cpu e memoria",
            "verificar alertas",
        ):
            self.assertTrue(self.commands.recognizes(text), text)
        for text in (
            "explique o uso de cpu no Linux",
            "como liberar espaço em disco?",
            "uso de cpu e memória",
            "qual o status do sistema solar",
            "o uso de cpu",
            "explique os alertas do sistema",
            "alertas do sistema solar",
            "crie alertas de cpu",
        ):
            self.assertFalse(self.commands.recognizes(text), text)

    def test_queries_answer_without_pending_reviews(self):
        outcome = self.commands.prepare("uso do processador", "UTC")
        self.assertEqual(outcome["routing"], "query")
        self.assertEqual(
            outcome["message"],
            "Consulta local, sem alterações: processador em 12% de uso, 8 núcleos lógicos.",
        )
        for text, fragment in (
            ("uso de memória", "50% de uso, 8,0 GiB de 16,0 GiB"),
            ("espaço em disco", "60,0 GiB livres de 100,0 GiB"),
            ("status do sistema", "Linux 6.1 (x86_64)"),
        ):
            outcome = self.commands.prepare(text, "UTC")
            self.assertEqual(outcome["routing"], "query")
            self.assertIn(fragment, outcome["message"])
        self.assertEqual(self.commands._pending, {})

    def test_the_alert_check_answers_as_a_read_only_query(self):
        info = SystemInfo(
            cpu_reader=iter([(0, 0), (88, 100)]).__next__,
            memory_reader=lambda: (16 * GIB, 1 * GIB),
            disk_reader=lambda: (100 * GIB, 40 * GIB, 60 * GIB),
            core_count=lambda: 8,
            sleep=lambda _: None,
        )
        outcome = self.build(info).prepare("alertas do sistema", "UTC")
        self.assertEqual(outcome["routing"], "query")
        self.assertIn("1 alerta: memória 94% (limite 85%)", outcome["message"])
        self.assertIn("processador 12% (limite 85%)", outcome["message"])
        self.assertNotIn("review", outcome)

    def test_disabled_missing_or_failing_reader_clarifies(self):
        def broken():
            raise OSError("detalhe interno")

        failing = self.build(SystemInfo(memory_reader=broken))
        for commands in (failing, self.build(None)):
            outcome = commands.prepare("uso de memória", "UTC")
            self.assertEqual(outcome["routing"], "clarification")
            self.assertNotIn("detalhe", outcome["message"])
        self.registry.publish(CapabilityStatus("system_info", CapabilityState.DISABLED))
        outcome = self.commands.prepare("uso de cpu", "UTC")
        self.assertEqual(outcome["routing"], "clarification")
        self.assertEqual(self.commands._pending, {})

    def test_help_mentions_queries_and_timer(self):
        message = self.commands.prepare("ajuda comandos", "UTC")["message"]
        self.assertIn("uso de cpu", message)
        self.assertIn("alertas do sistema", message)
        self.assertIn("timer", message)

    def apply(self, outcome):
        from regression_helpers import proposal

        review = outcome["review"]
        return self.commands(
            proposal(
                "commands",
                "apply",
                {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
            )
        )

    def test_timer_rewrites_to_the_reviewed_agenda_reminder(self):
        reminder = self.commands.prepare(
            "lembre-me de Temporizador de 5 minutos em 5 minutos", "UTC"
        )
        for text in (
            "criar timer 5 minutos",
            "Crie um timer de 5 minutos.",
            "defina um temporizador para 5 minutos",
            "colocar um cronômetro em 5 minutos",
            "timer 5 minutos",
            "temporizador de 5 minutos",
        ):
            self.assertTrue(self.commands.recognizes(text), text)
            outcome = self.commands.prepare(text, "UTC")
            self.assertEqual(outcome["routing"], "proposal", text)
            review = outcome["review"]
            self.assertEqual(review["capability"], "agenda")
            self.assertEqual(review["data"]["item"]["spec"]["message"], "Temporizador de 5 minutos")
            self.assertEqual(review["data"]["due_iso"], reminder["review"]["data"]["due_iso"])
            self.assertEqual(review["data"]["item"]["due"], self.now[0] + 300)
        self.assertFalse(self.agenda.path.exists())
        hours = self.commands.prepare("iniciar timer de 1 hora", "UTC")["review"]["data"]["item"]
        self.assertEqual(hours["spec"]["message"], "Temporizador de 1 hora")
        self.assertEqual(hours["due"], self.now[0] + 3600)

    def test_timer_confirmation_creates_exactly_one_agenda_item(self):
        outcome = self.commands.prepare("criar timer 30 segundos", "UTC")
        self.assertEqual(self.agenda.snapshot()["items"], [])
        from jarvis_core.receipts import EffectState

        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        items = self.agenda.snapshot()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["spec"]["message"], "Temporizador de 30 segundos")

    def test_incomplete_composite_or_out_of_range_timers(self):
        for text in (
            "criar timer",
            "criar timer 5",
            "timer de 5 minutos e toque uma música",
            "crie um timer de 5 minutos para estudar",
            "timer 5 dias",
            "como criar um timer de 5 minutos?",
        ):
            self.assertFalse(self.commands.recognizes(text), text)
        for text in ("criar timer 0 minutos", "criar timer 9999 horas"):
            self.assertTrue(self.commands.recognizes(text), text)
            self.assertEqual(self.commands.prepare(text, "UTC")["routing"], "clarification")
        self.assertEqual(self.commands.prepare("criar timer 5 minutos")["routing"], "clarification")
        self.assertEqual(self.commands._pending, {})

    def test_turn_api_answers_system_query_read_only(self):
        registry = self.registry
        runtime = CoreRuntime(registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3"))
        runtime.register_executor("commands", self.commands)
        server = LocalApiServer(runtime, registry, commands=self.commands)
        server.start()
        self.addCleanup(server.stop)
        import json
        from urllib.request import Request, urlopen

        request = Request(
            server.url + "/v1/turns",
            data=json.dumps(
                {"project_id": self.root.name, "text": "espaço em disco", "time_zone": "UTC"}
            ).encode(),
            headers={"Authorization": "Bearer " + server.token, "Content-Type": "application/json"},
        )
        with urlopen(request, timeout=3) as response:
            result = json.load(response)
        self.assertEqual(response.status, 201)
        self.assertEqual(result["routing"], "query")
        self.assertIsNone(result["command"])
        self.assertIn("60,0 GiB livres", result["response"]["content"])


if __name__ == "__main__":
    unittest.main()
