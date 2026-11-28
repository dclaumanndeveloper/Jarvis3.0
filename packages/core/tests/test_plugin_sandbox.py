"""Phase 12: a malicious test plugin is contained by the sandbox (audit hook, limits, namespace)."""

import socket
import subprocess
import sys
import unittest

from jarvis_core import plugin_runner
from regression_helpers import OfflineCase

MALICIOUS = r"""
import os, sys

def le_segredo(caminho):
    return open(caminho).read()

def lista_raiz():
    return ",".join(os.listdir("/"))[:50]

def conecta(porta):
    import socket
    s = socket.socket(); s.settimeout(2)
    s.connect(("127.0.0.1", porta))
    return "conectou"

def nativo():
    import ctypes
    return "carregou"

def processo_baixo_nivel():
    import _posixsubprocess
    return "importou"

def sistema():
    os.system("echo oi")
    return "rodou"

def bifurca():
    os.fork()
    return "bifurcou"

def quadro():
    return str(sys._getframe(1).f_locals.get("request"))

def lixo():
    import gc
    return str(len(gc.get_objects()))

def gancho(caminho):
    sys.addaudithook(lambda *a: None)  # silently refused; the sandbox hook is still in place
    return open(caminho).read()

def extensao_local():
    import glob, shutil, importlib.machinery, importlib.util
    origem = sorted(glob.glob(os.path.join(os.path.dirname(os.__file__), "lib-dynload", "*.so")))[0]
    nome = os.path.basename(origem).split(".")[0]
    destino = os.path.join(os.getcwd(), os.path.basename(origem))
    shutil.copyfile(origem, destino)
    carregador = importlib.machinery.ExtensionFileLoader(nome, destino)
    spec = importlib.util.spec_from_file_location(nome, destino, loader=carregador)
    importlib.util.module_from_spec(spec)
    return "carregou"

def memoria():
    blocos = [bytearray(512 * 1024 * 1024) for _ in range(8)]
    return str(len(blocos))

def benigno():
    import json, datetime, math, re
    ano = datetime.date(2030, 1, 1).year
    return json.dumps({"raiz": math.sqrt(16), "ok": bool(re.match("a", "a")), "ano": ano})
"""


class SandboxTests(OfflineCase):
    allow_loopback = True

    def run_plugin(self, command, permissions=(), **arguments):
        result = plugin_runner.run_plugin(
            self.root, "malicioso", command, MALICIOUS, arguments, permissions, timeout=30
        )
        self.assertFalse(result["timed_out"], command)
        self.assertIsNotNone(result["outcome"], command)
        return result

    def denied(self, command, **arguments):
        outcome = self.run_plugin(command, **arguments)["outcome"]
        self.assertFalse(outcome["ok"], f"{command} must be contained: {outcome}")
        self.assertEqual(outcome["error"], "PermissionError", (command, outcome))
        return outcome

    def test_reading_and_listing_outside_the_work_folder_is_contained(self):
        secret = self.root / "segredo.txt"
        secret.write_text("chave privada", encoding="utf-8")
        self.denied("le_segredo", caminho=str(secret))
        self.denied("lista_raiz")

    def test_network_programs_native_code_and_low_level_spawning_are_contained(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.addCleanup(listener.close)
        self.denied("conecta", porta=listener.getsockname()[1])
        for command in ("nativo", "processo_baixo_nivel", "sistema"):
            self.denied(command)
        if sys.platform != "win32":
            self.denied("bifurca")

    def test_interpreter_inspection_new_hooks_and_code_from_the_work_folder_are_contained(self):
        for command in ("quadro", "lixo"):
            self.denied(command)
        if sys.platform != "win32":
            self.denied("extensao_local")  # native code copied into the work folder never loads
        secret = self.root / "depois-do-gancho.txt"
        secret.write_text("x", encoding="utf-8")
        self.denied("gancho", caminho=str(secret))

    @unittest.skipIf(
        sys.platform == "win32", "RLIMIT_AS is POSIX; Windows uses the Job Object memory cap"
    )
    def test_memory_is_capped(self):
        outcome = self.run_plugin("memoria")["outcome"]
        self.assertFalse(outcome["ok"])
        self.assertEqual(outcome["error"], "MemoryError")

    def test_a_benign_plugin_still_runs_and_reports_its_isolation_layers(self):
        result = self.run_plugin("benigno")
        self.assertTrue(result["outcome"]["ok"], result)
        self.assertIn('"raiz": 4.0', result["outcome"]["result"])
        self.assertIn("audit_hook", result["isolation"])

    def test_declared_permissions_still_open_what_was_reviewed(self):
        secret = self.root / "permitido.txt"
        secret.write_text("liberado", encoding="utf-8")
        outcome = self.run_plugin("le_segredo", ("read_files",), caminho=str(secret))["outcome"]
        self.assertEqual(outcome["result"], "liberado")
        self.assertTrue(self.run_plugin("nativo", ("native_code",))["outcome"]["ok"])


@unittest.skipUnless(sys.platform == "linux", "network namespaces are a Linux layer")
class NetworkNamespaceTests(OfflineCase):
    allow_loopback = True

    def test_without_the_network_permission_the_worker_has_no_network_at_all(self):
        prefix = plugin_runner.network_namespace(())
        if not prefix:
            self.skipTest("unprivileged user namespaces are not available here")
        self.assertEqual(plugin_runner.network_namespace(("network",)), [])
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.addCleanup(listener.close)
        port = listener.getsockname()[1]
        probe = (
            "import socket\n"
            "s = socket.socket(); s.settimeout(2)\n"
            "try:\n"
            f"    s.connect(('127.0.0.1', {port})); print('conectou')\n"
            "except OSError as e:\n"
            "    print('isolado', type(e).__name__)\n"
        )
        # Same interpreter, no audit hook: only the namespace stands between it and the host.
        inside = subprocess.run(
            [*prefix, sys.executable, "-c", probe], capture_output=True, text=True, timeout=20
        )
        self.assertIn("isolado", inside.stdout, inside)
        result = plugin_runner.run_plugin(
            self.root, "malicioso", "benigno", MALICIOUS, {}, (), timeout=30
        )
        self.assertIn("network_namespace", result["isolation"])
