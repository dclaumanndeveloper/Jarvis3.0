"""Phase 15.11: a plugin call may run in a disposable Windows Sandbox VM (offline checks)."""

import json
from pathlib import Path

from jarvis_core import plugin_vm
from jarvis_core.plugins import PluginCatalog, PluginError
from jarvis_core.receipts import EffectState
from test_plugins import GOOD, PluginCase

OFFLINE = GOOD.replace('"permissions": ["network"]', '"permissions": []')


class ConfigTests(PluginCase):
    def test_the_vm_sees_three_folders_and_has_no_network_unless_declared(self):
        text = plugin_vm.config(Path("C:/Py"), Path("C:/in"), Path("C:/out"), [])
        self.assertIn("<Networking>Disable</Networking>", text)
        for switch in (
            "vGPU",
            "AudioInput",
            "VideoInput",
            "ClipboardRedirection",
            "PrinterRedirection",
        ):
            self.assertIn(f"<{switch}>Disable</{switch}>", text)
        self.assertIn("<ProtectedClient>Enable</ProtectedClient>", text)
        self.assertEqual(text.count("<MappedFolder>"), 3)
        self.assertEqual(
            text.count("<ReadOnly>true</ReadOnly>"), 2, "python and input are read-only"
        )
        self.assertIn("plugin_worker.py", text)
        self.assertIn("shutdown /s /t 0", text)
        self.assertIn(
            "<Networking>Default</Networking>",
            plugin_vm.config(Path("C:/Py"), Path("C:/in"), Path("C:/out"), ["network"]),
        )
        self.assertFalse(plugin_vm.available(platform="linux"))


class FakeSandbox:
    """Plays the VM: reads the request it was given and writes the worker's marked line."""

    def __init__(self, result=None, finish=True):
        self.result, self.finish, self.launched, self.closed = result, finish, [], 0

    def launch(self, wsb):
        self.launched.append(wsb.read_text(encoding="utf-8"))
        root = wsb.parent
        request = json.loads((root / "in" / "request.json").read_text(encoding="utf-8"))
        self.request = request
        assert (root / "in" / "plugin_worker.py").is_file()
        if self.finish:
            outcome = self.result or {"ok": True, "result": "sol em Recife"}
            (root / "out" / "result.txt").write_text(
                "ruído\n" + request["marker"] + json.dumps(outcome) + "\n", encoding="utf-8"
            )
            (root / "out" / "done.txt").write_text("done", encoding="utf-8")
        return None

    def close(self):
        self.closed += 1


class RunTests(PluginCase):
    def run_vm(self, sandbox, **options):
        clock = options.pop("clock", None) or (lambda: 0.0)
        return plugin_vm.run_in_sandbox(
            self.data,
            "clima",
            "clima",
            OFFLINE,
            {"cidade": "Recife"},
            [],
            launch=sandbox.launch,
            running=lambda: set(),
            close=sandbox.close,
            sleep=lambda _: None,
            clock=clock,
            python_dir=self.root,
            **options,
        )

    def test_the_result_comes_back_and_the_folders_are_removed(self):
        sandbox = FakeSandbox()
        result = self.run_vm(sandbox)
        self.assertEqual(result["outcome"], {"ok": True, "result": "sol em Recife"})
        self.assertIn("windows_sandbox_vm", result["isolation"])
        self.assertIn("network_disabled", result["isolation"])
        self.assertEqual(sandbox.closed, 1)
        self.assertEqual(sandbox.request["workdir"], "C:\\Jarvis\\work")
        self.assertEqual(
            list((self.data / "plugin_work").iterdir()), [], "nothing is left on the host"
        )

    def test_a_vm_that_never_finishes_is_closed_and_reports_a_timeout(self):
        ticks = iter(range(0, 1000, 60))
        sandbox = FakeSandbox(finish=False)
        result = self.run_vm(sandbox, clock=lambda: float(next(ticks)), timeout=180)
        self.assertTrue(result["timed_out"])
        self.assertIsNone(result["outcome"])
        self.assertEqual(sandbox.closed, 1)

    def test_an_open_sandbox_blocks_the_run(self):
        with self.assertRaisesRegex(OSError, "já está aberto"):
            plugin_vm.run_in_sandbox(
                self.data,
                "clima",
                "clima",
                OFFLINE,
                {},
                [],
                running=lambda: {"windowssandboxclient.exe"},
                launch=lambda _: self.fail("must not launch"),
            )


class CatalogTests(PluginCase):
    def setUp(self):
        super().setUp()
        self.sandbox = FakeSandbox()
        self.available = [True]

        def vm_runner(data_dir, name, command, source, arguments, permissions, *, timeout):
            self.vm_timeout = timeout
            return plugin_vm.run_in_sandbox(
                data_dir,
                name,
                command,
                source,
                arguments,
                permissions,
                timeout=timeout,
                launch=self.sandbox.launch,
                running=lambda: set(),
                close=self.sandbox.close,
                sleep=lambda _: None,
                clock=lambda: 0.0,
                python_dir=self.root,
            )

        self.catalog = PluginCatalog(
            self.data,
            clock=lambda: self.ticks[0],
            vm_runner=vm_runner,
            vm_available=lambda: self.available[0],
            runner=lambda *a, **k: self.fail("host runner used"),
        )
        self.write("clima", OFFLINE)
        self.approve()

    def test_the_vm_is_chosen_in_the_review_and_bound_to_it(self):
        self.assertTrue(self.catalog.status()["vm_available"])
        review = self.catalog.prepare(
            "call",
            {
                "name": "clima",
                "command": "clima",
                "arguments": {"cidade": "Recife"},
                "isolation": "vm",
            },
        )
        self.assertIn("MÁQUINA VIRTUAL DESCARTÁVEL", review["preview"]["effect"])
        self.assertIn("sem rede", review["preview"]["effect"])
        self.assertEqual(review["preview"]["timeout"], plugin_vm.VM_TIMEOUT)
        self.assertIn("Windows Sandbox", self.catalog.summary(review))
        receipt = self.confirm(review, "call")
        self.assertEqual(receipt.state, EffectState.DISPATCHED, receipt.message)
        self.assertEqual(self.vm_timeout, plugin_vm.VM_TIMEOUT)
        self.assertEqual(self.catalog.status()["results"][0]["output"], "sol em Recife")
        self.assertIn("windows_sandbox_vm", self.catalog.status()["results"][0]["isolation"])

    def test_without_the_sandbox_the_vm_is_refused_and_nothing_runs(self):
        self.available[0] = False
        with self.assertRaisesRegex(PluginError, "não está disponível"):
            self.catalog.prepare(
                "call",
                {
                    "name": "clima",
                    "command": "clima",
                    "arguments": {"cidade": "x"},
                    "isolation": "vm",
                },
            )
        with self.assertRaises(PluginError):
            self.catalog.prepare(
                "call",
                {
                    "name": "clima",
                    "command": "clima",
                    "arguments": {"cidade": "x"},
                    "isolation": "docker",
                },
            )
        self.available[0] = True
        review = self.catalog.prepare(
            "call",
            {"name": "clima", "command": "clima", "arguments": {"cidade": "x"}, "isolation": "vm"},
        )
        self.available[0] = False
        receipt = self.confirm(review, "call")
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertEqual(self.sandbox.launched, [])
