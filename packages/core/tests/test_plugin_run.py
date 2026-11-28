import os
import time
from pathlib import Path
from unittest.mock import patch

from jarvis_core import plugins
from jarvis_core.plugins import PluginCatalog, PluginError
from jarvis_core.receipts import EffectState
from test_plugins import PluginCase


def source(permissions, root):
    return f'''import os, sys
PLUGIN = {{
    "name": "Teste", "permissions": {permissions!r},
    "commands": [
        {{"name": "eco", "description": "e", "parameters": [{{"name": "texto", "type": "str"}}]}},
        {{"name": "soma", "description": "s", "parameters": [{{"name": "a", "type": "int"}}, {{"name": "b", "type": "int", "required": False}}]}},
        {{"name": "rede", "description": "r"}}, {{"name": "escreve_fora", "description": "w", "parameters": [{{"name": "caminho", "type": "str"}}]}},
        {{"name": "escreve_dentro", "description": "w"}}, {{"name": "roda", "description": "p"}}, {{"name": "nativo", "description": "n"}},
        {{"name": "le", "description": "l", "parameters": [{{"name": "caminho", "type": "str"}}]}}, {{"name": "ambiente", "description": "e"}},
        {{"name": "dorme", "description": "d"}}, {{"name": "grita", "description": "g"}}, {{"name": "quebra", "description": "q"}},
        {{"name": "sai", "description": "s"}}, {{"name": "tipo_ruim", "description": "t"}}, {{"name": "grande", "description": "g"}},
        {{"name": "filho", "description": "f"}}, {{"name": "lista", "description": "l"}},
    ],
}}


def eco(texto):
    return "eco:" + texto


def soma(a, b=0):
    return a + b


def rede():
    import socket
    s = socket.socket()
    s.settimeout(1)
    s.connect(("127.0.0.1", 1))
    return "conectou"


def escreve_fora(caminho):
    open(caminho, "w").write("x")
    return "escreveu"


def escreve_dentro():
    open("dentro.txt", "w").write("ok")
    return open("dentro.txt").read() + "|" + os.getcwd()


def roda():
    import subprocess
    return subprocess.run([sys.executable, "-c", "print(1)"], capture_output=True).stdout.decode().strip()


def nativo():
    import ctypes
    ctypes.CDLL(None) if os.name != "nt" else ctypes.WinDLL("kernel32")
    return "carregou"


def le(caminho):
    return open(caminho).read()[:20]


def ambiente():
    return os.environ.get("JARVIS_TEST_SECRET", "ausente") + "|" + os.getcwd() + "|" + os.environ.get("TMPDIR", os.environ.get("TEMP", ""))


def dorme():
    import time
    time.sleep(60)


def grita():
    print("ruído")
    os.write(1, b"lixo sem marcador\\n")
    sys.stderr.write("erro")
    return "ok"


def quebra():
    raise ValueError("falhou de propósito")


def sai():
    raise SystemExit(3)


def tipo_ruim():
    return object()


def grande():
    return "x" * 9000


def lista():
    return {{"a": [1, 2, 3], "ok": True}}


def filho():
    import subprocess, time
    subprocess.Popen([sys.executable, "-c", "import time, pathlib\\ntime.sleep(8)\\npathlib.Path({str(root)!r}).write_text('vivo')"])
    time.sleep(60)
'''


class RunCase(PluginCase):
    def setUp(self):
        super().setUp()
        self.marker = self.root / "filho-vivo"

    def install(self, name, permissions=()):
        self.write(name, source(list(permissions), self.marker))
        receipt = self.confirm(self.review("approve", name), "approve")
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)

    def call(self, name, command, **arguments):
        review = self.catalog.prepare("call", {"name": name, "command": command, "arguments": arguments})
        return self.confirm(review, "call")

    def last(self):
        return self.catalog.status()["results"][0]


class GateTests(RunCase):
    def setUp(self):
        super().setUp()
        self.calls = []

        def runner(data_dir, name, command, src, arguments, permissions, *, timeout):
            self.calls.append((name, command, arguments, tuple(permissions), timeout))
            return {"timed_out": False, "seconds": 0.1, "exit_code": 0, "truncated": False,
                    "outcome": {"ok": True, "result": "feito"}}

        self.runner = runner
        self.catalog = PluginCatalog(self.data, clock=lambda: self.ticks[0], runner=runner)
        self.install("teste", ("network",))

    def test_review_shows_the_exact_call_and_runs_nothing(self):
        review = self.catalog.prepare("call", {"name": "teste", "command": "soma", "arguments": {"b": 2, "a": 1}})
        preview = review["preview"]
        self.assertEqual(preview["arguments"], {"a": 1, "b": 2})
        self.assertEqual(preview["permission_labels"], {"network": "usar a rede"})
        self.assertIn("EXECUTA o código", preview["effect"])
        self.assertIn("NÃO é uma garantia", preview["effect"])
        self.assertEqual(self.calls, [])
        keys = {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}
        self.assertEqual(self.catalog.action(keys), "call")
        self.assertIn("EXECUTAR o comando soma", self.catalog.summary(keys))

    def test_only_approved_declared_and_well_typed_calls_can_be_reviewed(self):
        self.write("solto", source([], self.marker))
        bad = (
            {"name": "solto", "command": "eco", "arguments": {"texto": "x"}},
            {"name": "nao_existe", "command": "eco", "arguments": {}},
            {"name": "teste", "command": "inexistente", "arguments": {}},
            {"name": "teste", "command": "eco", "arguments": {}},
            {"name": "teste", "command": "eco", "arguments": {"texto": 5}},
            {"name": "teste", "command": "eco", "arguments": {"texto": "x", "extra": 1}},
            {"name": "teste", "command": "eco", "arguments": {"texto": "x" * 2001}},
            {"name": "teste", "command": "eco", "arguments": {"texto": "a\0b"}},
            {"name": "teste", "command": "eco", "arguments": "texto"},
            {"name": "teste", "command": "soma", "arguments": {"a": True}},
            {"name": "teste", "command": "soma", "arguments": {"a": 1.5}},
            {"name": "teste", "command": "soma", "arguments": {"a": 2**60}},
            {"name": "teste", "command": 5, "arguments": {}},
        )
        for payload in bad:
            with self.assertRaises(PluginError, msg=str(payload)):
                self.catalog.prepare("call", payload)
        self.assertEqual(self.calls, [])

    def test_a_confirmed_call_reaches_the_runner_once_with_the_reviewed_values(self):
        review = self.catalog.prepare("call", {"name": "teste", "command": "eco", "arguments": {"texto": "oi"}})
        receipt = self.confirm(review, "call")
        self.assertEqual(receipt.state, EffectState.DISPATCHED, receipt.message)
        self.assertIs(receipt.evidence["state_verified"], False)
        self.assertEqual(self.calls, [("teste", "eco", {"texto": "oi"}, ("network",), plugins.CALL_TIMEOUT)])
        self.assertEqual(self.last()["output"], "feito")
        self.assertEqual(self.confirm(review, "call").state, EffectState.FAILED)
        self.assertEqual(len(self.calls), 1)

    def test_a_revoked_or_changed_plugin_never_runs(self):
        review = self.catalog.prepare("call", {"name": "teste", "command": "eco", "arguments": {"texto": "oi"}})
        self.confirm(self.review("revoke", "teste"), "revoke")
        receipt = self.confirm(review, "call")
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertTrue(receipt.evidence["execution_skipped"])
        self.install("teste")
        review = self.catalog.prepare("call", {"name": "teste", "command": "eco", "arguments": {"texto": "oi"}})
        (self.folder / "teste.py").write_text(source([], self.marker) + "\n# editado\n", encoding="utf-8")
        self.assertEqual(self.confirm(review, "call").state, EffectState.FAILED)
        with self.assertRaises(PluginError):
            self.catalog.prepare("call", {"name": "teste", "command": "eco", "arguments": {"texto": "oi"}})
        self.assertEqual(self.calls, [])

    def test_permissions_changed_in_the_manifest_never_run(self):
        review = self.catalog.prepare("call", {"name": "teste", "command": "eco", "arguments": {"texto": "oi"}})
        (self.folder / "teste.py").write_text(source(["network", "run_programs"], self.marker), encoding="utf-8")
        self.assertEqual(self.confirm(review, "call").state, EffectState.FAILED)
        self.assertEqual(self.calls, [])

    def test_only_one_plugin_runs_at_a_time(self):
        review = self.catalog.prepare("call", {"name": "teste", "command": "eco", "arguments": {"texto": "oi"}})
        self.catalog._busy.acquire()
        try:
            receipt = self.confirm(review, "call")
        finally:
            self.catalog._busy.release()
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertEqual(self.calls, [])

    def test_runner_outcomes_map_to_honest_receipts(self):
        cases = (
            ({"timed_out": True, "outcome": None, "exit_code": None}, EffectState.UNCERTAIN),
            ({"timed_out": False, "outcome": None, "exit_code": -9}, EffectState.UNCERTAIN),
            ({"timed_out": False, "outcome": {"ok": False, "error": "ValueError", "message": "x"}, "exit_code": 0}, EffectState.FAILED),
        )
        for result, state in cases:
            self.catalog._runner = lambda *a, _r=result, **k: {"seconds": 1, "truncated": False, **_r}
            receipt = self.confirm(self.catalog.prepare("call", {"name": "teste", "command": "rede", "arguments": {}}), "call")
            self.assertEqual(receipt.state, state, result)
            self.assertNotIn("verificado", receipt.message.lower() if state is EffectState.FAILED else "")
        def refuse(*a, **k):
            raise OSError("sem processo")
        self.catalog._runner = refuse
        receipt = self.confirm(self.catalog.prepare("call", {"name": "teste", "command": "rede", "arguments": {}}), "call")
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertTrue(receipt.evidence["execution_skipped"])
        self.assertFalse(self.catalog._busy.locked())

    def test_results_are_bounded_and_reset_with_the_project(self):
        for index in range(7):
            self.confirm(self.catalog.prepare("call", {"name": "teste", "command": "eco", "arguments": {"texto": str(index)}}), "call")
        self.assertEqual(len(self.catalog.status()["results"]), 5)
        self.catalog.discard()
        self.assertEqual(len(self.catalog.status()["results"]), 5, "discarding a review keeps results")
        self.catalog.reset()
        self.assertEqual(self.catalog.status()["results"], [])


class WorkerTests(RunCase):
    def run_command(self, command, permissions=(), plugin="teste", **arguments):
        self.install(plugin, permissions)
        receipt = self.call(plugin, command, **arguments)
        return receipt, self.last()

    def test_a_real_worker_returns_text_numbers_and_lists(self):
        receipt, result = self.run_command("eco", texto="olá")
        self.assertEqual(receipt.state, EffectState.DISPATCHED, receipt.message)
        self.assertEqual(result["output"], "eco:olá")
        self.assertEqual(self.call("teste", "soma", a=2, b=3).state, EffectState.DISPATCHED)
        self.assertEqual(self.last()["output"], "5")
        self.call("teste", "lista")
        self.assertEqual(self.last()["output"], '{"a": [1, 2, 3], "ok": true}')

    def test_environment_is_minimal_and_the_work_folder_is_temporary(self):
        os.environ["JARVIS_TEST_SECRET"] = "segredo"
        self.addCleanup(os.environ.pop, "JARVIS_TEST_SECRET", None)
        _, result = self.run_command("ambiente")
        secret, cwd, tmp = result["output"].split("|")
        self.assertEqual(secret, "ausente")
        self.assertIn("plugin_work", cwd)
        self.assertEqual(Path(tmp).name, Path(cwd).name)
        self.assertFalse(Path(cwd).exists(), "the work folder is deleted afterwards")
        self.assertEqual(list((self.data / "plugin_work").iterdir()), [])

    def test_undeclared_permissions_are_denied_and_declared_ones_work(self):
        outside = self.root / "fora.txt"
        runs = {
            "rede": ("PermissionError", "network", None),
            "roda": ("PermissionError", "run_programs", "1"),
            "nativo": ("PermissionError", "native_code", "carregou"),
        }
        for command, (denied, permission, allowed) in runs.items():
            _, result = self.run_command(command)
            self.assertIn(denied, result["error"], f"{command} must be denied by default")
            self.catalog.reset()
            _, result = self.run_command(command, (permission,))
            if allowed is None:
                self.assertNotIn("PermissionError", result["error"], "declared network is allowed")
            else:
                self.assertEqual(result["output"], allowed, command)
            self.catalog.reset()
        _, result = self.run_command("escreve_fora", caminho=str(outside))
        self.assertIn("PermissionError", result["error"])
        self.assertFalse(outside.exists())
        self.catalog.reset()
        _, result = self.run_command("escreve_fora", ("write_files",), caminho=str(outside))
        self.assertEqual(result["output"], "escreveu")
        self.assertTrue(outside.exists())

    def test_writing_inside_the_work_folder_needs_no_permission(self):
        _, result = self.run_command("escreve_dentro")
        self.assertTrue(result["output"].startswith("ok|"), result)

    def test_reading_outside_the_work_folder_needs_the_read_files_permission(self):
        secret = self.root / "leitura.txt"
        secret.write_text("conteudo legivel", encoding="utf-8")
        _, result = self.run_command("le", caminho=str(secret))
        self.assertIn("PermissionError", result["error"])
        self.catalog.reset()
        _, result = self.run_command("le", ("read_files",), caminho=str(secret))
        self.assertEqual(result["output"], "conteudo legivel")

    def test_noise_on_stdout_stderr_and_fd_one_does_not_break_the_protocol(self):
        receipt, result = self.run_command("grita")
        self.assertEqual(receipt.state, EffectState.DISPATCHED, receipt.message)
        self.assertEqual(result["output"], "ok")

    def test_errors_exits_and_bad_results_are_failures_with_the_error_kind(self):
        for command, kind in (("quebra", "ValueError"), ("sai", "SystemExit"), ("tipo_ruim", "TypeError"), ("grande", "ValueError")):
            receipt, result = self.run_command(command)
            self.assertEqual(receipt.state, EffectState.FAILED, command)
            self.assertIn(kind, result["error"], command)
            self.assertFalse(result["ok"])
            self.catalog.reset()

    def test_timeout_kills_the_whole_process_tree_and_is_uncertain(self):
        with patch.object(plugins, "CALL_TIMEOUT", 3):
            started = time.monotonic()
            receipt, result = self.run_command("filho", ("run_programs",))
        self.assertLess(time.monotonic() - started, 25)
        self.assertEqual(receipt.state, EffectState.UNCERTAIN)
        self.assertIn("excedeu", receipt.message.lower())
        self.assertIn("Excedeu", result["error"])
        time.sleep(7)
        self.assertFalse(self.marker.exists(), "the grandchild must die with the tree")
        self.assertEqual(self.confirm(self.catalog.prepare("call", {"name": "teste", "command": "eco", "arguments": {"texto": "x"}}), "call").state, EffectState.DISPATCHED)

    def test_the_worker_never_reads_the_file_again_it_gets_the_checked_source(self):
        self.install("teste")
        review = self.catalog.prepare("call", {"name": "teste", "command": "eco", "arguments": {"texto": "x"}})
        original = plugins.PluginCatalog._load
        swapped = []

        def load(catalog, name):
            result = original(catalog, name)
            if not swapped:
                swapped.append(1)
                (self.folder / "teste.py").write_text("raise SystemExit('trocado')\n", encoding="utf-8")
            return result

        with patch.object(plugins.PluginCatalog, "_load", load):
            receipt = self.confirm(review, "call")
        self.assertEqual(receipt.state, EffectState.DISPATCHED, receipt.message)
        self.assertEqual(self.last()["output"], "eco:x", "the checked source ran, not the swapped file")
