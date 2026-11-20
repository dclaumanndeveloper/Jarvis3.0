"""Reviewed start, readiness and stop of a local llama-server.

Logic tests use fake processes. A few tests start a real process: a tiny Python script named
``llama-server`` that listens on loopback and answers ``/v1/models`` like the real one. They are
skipped on Windows. No model is loaded and no real llama.cpp runs.
"""

import hashlib
import json
import os
import socket
import stat
import struct
import sys
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.gguf_models import GGUFModels
from jarvis_core.llama_server import LlamaServer, ServerError, alias_for, file_sha256
from jarvis_core.local_api import LocalApiServer
from jarvis_core.projects import ProjectCatalog
from jarvis_core.receipts import EffectState
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from regression_helpers import OfflineCase, proposal

REAL = unittest.skipIf(sys.platform == "win32", "uses a real POSIX script as the server")

SCRIPT = """#!{python}
import http.server, json, os, signal, sys, threading, time

MODE = "{mode}"
args = sys.argv[1:]
option = lambda name: args[args.index(name) + 1]
alias, port = option("--alias"), int(option("--port"))
assert option("--host") == "127.0.0.1"
print("ARGS " + json.dumps(args), flush=True)
print("ENV " + ",".join(sorted(os.environ)), flush=True)
if MODE == "crash":
    print("erro: modelo invalido", file=sys.stderr, flush=True)
    sys.exit(3)
if MODE == "silent":
    time.sleep(60)
if MODE == "stubborn":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.dumps({{"data": [{{"id": alias}}]}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


server = http.server.HTTPServer(("127.0.0.1", port), Handler)
if MODE == "die_after_ready":
    threading.Timer(1.0, lambda: os._exit(7)).start()
server.serve_forever()
"""


def gguf_bytes(size=4096):
    return b"GGUF" + struct.pack("<IQQ", 3, 2, 5) + bytes(size - 24)


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def wait_for(condition, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.05)
    return False


class FakeProcess:
    """Stands in for the started process; never touches real signals."""

    def __init__(self, pid=424242, lines=()):
        self.pid, self.stdout, self.code, self.signals = pid, list(lines), None, []

    def poll(self):
        return self.code

    def signal(self, hard):
        self.signals.append("kill" if hard else "term")
        self.code = -9 if hard else -15


class Base(OfflineCase):
    def setUp(self):
        super().setUp()
        self.data = self.root / "dados"
        self.models = GGUFModels(self.data, min_size=1024, margin=0)
        self.addCleanup(self.models.close)
        self.install("tiny.gguf")
        self.binary = self.root / "bin" / "llama-server"
        self.binary.parent.mkdir()
        self.binary.write_text("#!/bin/sh\nexit 0\n")
        self.binary.chmod(0o755)

    def install(self, name, size=4096):
        folder = self.data / "models"
        folder.mkdir(parents=True, exist_ok=True)
        content = gguf_bytes(size)
        (folder / name).write_bytes(content)
        (folder / (name + ".sha256")).write_text(
            json.dumps({"sha256": hashlib.sha256(content).hexdigest(), "size": size})
        )

    def build(self, **options):
        options.setdefault("free_port", lambda port: True)
        server = LlamaServer(self.data, models=self.models, **options)
        self.addCleanup(server.close)
        return server

    def review(self, server, **overrides):
        payload = {"binary": str(self.binary), "model": "tiny.gguf", **overrides}
        return server.prepare("start", payload)

    def confirm(self, server, review):
        return server(
            proposal(
                "llama_server", "start", {k: review[k] for k in ("request_id", "payload_hash")}
            )
        )

    def audit(self, server):
        out = []
        server.drain_audit(lambda summary, receipt: out.append((summary, receipt)))
        return out


@unittest.skipIf(sys.platform == "win32", "POSIX executable bits")
class ReviewTests(Base):
    def test_a_review_shows_the_exact_command_hashes_and_effect_and_starts_nothing(self):
        spawned = []
        server = self.build(spawn=lambda *a: spawned.append(a))
        review = self.review(server, port=8123, threads=3, context=2048)
        preview = review["preview"]
        binary = self.binary.resolve()
        self.assertEqual(
            preview["command"],
            [
                str(binary),
                "-m",
                str(self.data / "models" / "tiny.gguf"),
                "--host",
                "127.0.0.1",
                "--port",
                "8123",
                "-c",
                "2048",
                "-t",
                "3",
                "--alias",
                "tiny",
            ],
        )
        self.assertEqual(preview["binary_sha256"], file_sha256(self.binary))
        self.assertEqual(preview["model_sha256"], hashlib.sha256(gguf_bytes()).hexdigest())
        self.assertEqual((preview["url"], preview["alias"]), ("http://127.0.0.1:8123", "tiny"))
        self.assertIn("sem shell", preview["effect"])
        self.assertIn("reinício automático", preview["effect"])
        self.assertEqual(spawned, [])
        self.assertEqual(server.status()["state"], "stopped")
        summary = server.summary({k: review[k] for k in ("request_id", "payload_hash")})
        self.assertIn("tiny.gguf", summary)
        self.assertIn(file_sha256(self.binary)[:12], summary)

    def test_gpu_layers_are_passed_only_when_asked_for(self):
        server = self.build()
        self.assertNotIn("-ngl", self.review(server)["preview"]["command"])
        command = self.review(server, gpu_layers=35)["preview"]["command"]
        self.assertEqual(command[command.index("-ngl") + 1], "35")
        self.assertNotIn("-ngl", self.review(server, gpu_layers=None)["preview"]["command"])

    def test_the_binary_must_be_an_absolute_executable_called_llama_server(self):
        server = self.build()
        other = self.root / "bin" / "outro"
        other.write_text("x")
        other.chmod(0o755)
        plain = self.root / "bin" / "llama-server-plain"
        plain.write_text("x")
        plain.chmod(0o644)
        link = self.root / "bin" / "llama-server-link"
        link.symlink_to(self.binary)
        for bad in (
            "llama-server",
            "bin/llama-server",
            str(other),
            str(plain),
            str(self.root / "nada"),
            str(self.root / "bin"),
            "",
            " ",
            None,
            5,
            "x" * 2000,
            "a\0b",
        ):
            with self.assertRaises(ServerError, msg=str(bad)[:30]):
                self.review(server, binary=bad)
        self.assertEqual(
            self.review(server, binary=str(link))["preview"]["binary"], str(self.binary.resolve())
        )

    def test_the_model_must_be_an_installed_one_with_a_recorded_sha256(self):
        server = self.build()
        (self.data / "models" / "sem-sha.gguf").write_bytes(gguf_bytes())
        for bad in ("nada.gguf", "sem-sha.gguf", "../tiny.gguf", "", None, 5):
            with self.assertRaises(ServerError, msg=str(bad)):
                self.review(server, model=bad)
        self.assertEqual([item["name"] for item in server.status()["models"]], ["tiny.gguf"])

    def test_numbers_are_strict_and_bounded(self):
        server = self.build()
        for key, bad in (
            ("port", True),
            ("port", 80),
            ("port", 70000),
            ("port", "8080"),
            ("port", 8080.5),
            ("threads", 0),
            ("threads", 999),
            ("threads", False),
            ("context", 100),
            ("context", 10**7),
            ("context", "4096"),
            ("gpu_layers", -1),
            ("gpu_layers", 1000),
            ("gpu_layers", True),
        ):
            with self.assertRaises(ServerError, msg=f"{key}={bad!r}"):
                self.review(server, **{key: bad})
        for payload in ({"binary": str(self.binary)}, {"model": "tiny.gguf"}):
            with self.assertRaises(ServerError):
                server.prepare("start", payload)
        with self.assertRaises(ServerError):
            self.review(server, extra=1)
        with self.assertRaises(ServerError):
            server.prepare("stop", {})
        route = {
            "action": "start",
            "project_id": "p",
            "binary": str(self.binary),
            "model": "tiny.gguf",
        }
        self.assertEqual(server.prepare("start", route)["preview"]["port"], 8080)

    def test_a_port_in_use_is_refused_and_so_is_a_second_server(self):
        busy = self.build(free_port=lambda port: False)
        with self.assertRaisesRegex(ServerError, "já está em uso"):
            self.review(busy)
        process = FakeProcess()
        server = self.build(spawn=lambda *a: process, probe=lambda *a: False, poll=0.01)
        self.assertEqual(self.confirm(server, self.review(server)).state, EffectState.DISPATCHED)
        with self.assertRaisesRegex(ServerError, "Já há um servidor"):
            self.review(server)

    def test_reviews_expire_are_single_use_and_capped(self):
        now = [0.0]
        server = self.build(clock=lambda: now[0])
        review = self.review(server)
        now[0] = 301
        self.assertEqual(self.confirm(server, review).state, EffectState.FAILED)
        for _ in range(3):
            self.review(server)
        with self.assertRaisesRegex(ServerError, "Descarte"):
            self.review(server)
        server.discard()
        self.review(server)

    def test_a_memory_unrelated_alias_is_derived_from_the_file_name(self):
        self.assertEqual(alias_for("Qwen2.5-7B_Q4.gguf"), "Qwen2.5-7B_Q4")
        self.assertEqual(alias_for("a b/c.gguf"), "a-b-c")
        self.assertEqual(len(alias_for("x" * 90 + ".gguf")), 64)


@unittest.skipIf(sys.platform == "win32", "POSIX executable bits")
class ConfirmTests(Base):
    def started(self, **options):
        process = FakeProcess(lines=[b"carregando\n"])
        calls = []

        def spawn(argv, cwd, env):
            calls.append((argv, cwd, env))
            return process

        options.setdefault("probe", lambda *a: False)
        options.setdefault("poll", 0.01)
        server = self.build(spawn=spawn, **options)
        return server, process, calls

    def test_confirming_rechecks_and_spawns_with_a_list_a_fixed_cwd_and_a_minimal_environment(self):
        os.environ["JARVIS_TEST_SECRET"] = "segredo"
        self.addCleanup(os.environ.pop, "JARVIS_TEST_SECRET", None)
        server, process, calls = self.started()
        review = self.review(server)
        receipt = self.confirm(server, review)
        self.assertEqual(receipt.state, EffectState.DISPATCHED)
        argv, cwd, env = calls[0]
        self.assertEqual(argv, review["preview"]["command"])
        self.assertEqual(cwd, str(self.data / "models"))
        self.assertNotIn("JARVIS_TEST_SECRET", env)
        self.assertTrue(
            set(env) <= set(__import__("jarvis_core.llama_server", fromlist=["x"]).ENV_KEEP)
        )
        self.assertEqual(server.status()["state"], "starting")
        self.assertEqual(self.confirm(server, review).state, EffectState.FAILED, "single use")
        self.assertEqual(len(calls), 1)

    def test_a_program_model_or_port_changed_after_the_review_is_not_started(self):
        for change in (
            lambda: self.binary.write_text("#!/bin/sh\necho trocado\n"),
            lambda: (self.data / "models" / "tiny.gguf.sha256").write_text(
                json.dumps({"sha256": "0" * 64, "size": 4096})
            ),
            lambda: (self.data / "models" / "tiny.gguf").unlink(),
        ):
            server, _, calls = self.started()
            review = self.review(server)
            change()
            receipt = self.confirm(server, review)
            self.assertEqual(receipt.state, EffectState.FAILED)
            self.assertTrue(receipt.evidence["execution_skipped"])
            self.assertEqual(calls, [])
            self.binary.write_text("#!/bin/sh\nexit 0\n")
            self.install("tiny.gguf")
        taken = [True]
        server, _, calls = self.started(free_port=lambda port: taken[0])
        review = self.review(server)
        taken[0] = False
        self.assertEqual(self.confirm(server, review).state, EffectState.FAILED)
        self.assertEqual(calls, [])

    def test_a_spawn_failure_is_a_short_failed_receipt(self):
        def broken(*args):
            raise OSError("/usr/bin/segredo: permission denied")

        server = self.build(spawn=broken)
        receipt = self.confirm(server, self.review(server))
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertNotIn("segredo", receipt.message)
        self.assertEqual(server.status()["state"], "stopped")

    def test_ready_is_only_declared_after_the_probe_answers_and_is_audited_as_verified(self):
        answers = iter([False, False, True])
        server, process, _ = self.started(probe=lambda port, alias: next(answers, True))
        self.confirm(server, self.review(server))
        self.assertTrue(wait_for(lambda: server.status()["state"] == "ready"))
        status = server.status()
        self.assertEqual((status["url"], status["alias"]), ("http://127.0.0.1:8080", "tiny"))
        self.assertIn("carregando", status["log"])
        done = self.audit(server)
        self.assertEqual(len(done), 1)
        self.assertEqual(done[0][1].state, EffectState.CONFIRMED)
        self.assertTrue(done[0][1].evidence["state_verified"])

    def test_not_ready_in_time_ends_the_process_and_is_failed(self):
        server, process, _ = self.started(ready_timeout=0.2, grace=0.1)
        self.confirm(server, self.review(server))
        self.assertTrue(wait_for(lambda: server.status()["state"] == "failed"))
        self.assertIn("não ficou pronto", server.status()["message"])
        self.assertIn("term", process.signals)
        done = self.audit(server)
        self.assertEqual([item[1].state for item in done], [EffectState.FAILED])
        self.assertFalse((self.data / "llama-server.pid.json").exists())

    def test_exiting_early_is_failed_with_the_last_log_lines(self):
        server, process, _ = self.started()
        self.confirm(server, self.review(server))
        process.code = 3
        self.assertTrue(wait_for(lambda: server.status()["state"] == "failed"))
        message = server.status()["message"]
        self.assertIn("código 3", message)
        self.assertIn("carregando", message)
        self.assertEqual(self.audit(server)[0][1].state, EffectState.FAILED)

    def test_stopping_is_one_click_audited_and_removes_the_pid_record(self):
        server, process, _ = self.started(probe=lambda *a: True, grace=0.1)
        self.confirm(server, self.review(server))
        self.assertTrue(wait_for(lambda: server.status()["state"] == "ready"))
        self.assertTrue((self.data / "llama-server.pid.json").exists())
        self.audit(server)
        result = server.stop()
        self.assertIn("encerrado", result["message"])
        self.assertEqual(process.signals, ["term"])
        self.assertEqual(server.status()["state"], "stopped")
        self.assertFalse((self.data / "llama-server.pid.json").exists())
        done = self.audit(server)
        self.assertEqual(
            (done[0][1].state, done[0][0]), (EffectState.CONFIRMED, "llama-server: parar tiny.gguf")
        )
        self.assertTrue(done[0][1].evidence["state_verified"])
        self.assertIn("Nenhum servidor", server.stop()["message"])

    def test_a_process_that_will_not_die_is_uncertain_not_confirmed(self):
        class Stubborn(FakeProcess):
            def signal(self, hard):
                self.signals.append("kill" if hard else "term")

        process = Stubborn()
        server = self.build(spawn=lambda *a: process, probe=lambda *a: True, grace=0.05, poll=0.01)
        self.confirm(server, self.review(server))
        self.assertTrue(wait_for(lambda: server.status()["state"] == "ready"))
        server.stop()
        self.assertEqual(process.signals, ["term", "kill"])
        self.assertEqual(server.status()["state"], "failed")
        self.assertEqual(self.audit(server)[-1][1].state, EffectState.UNCERTAIN)

    def test_discarding_reviews_never_stops_a_running_server_but_closing_does(self):
        server, process, _ = self.started(probe=lambda *a: True, grace=0.1)
        self.confirm(server, self.review(server))
        self.assertTrue(wait_for(lambda: server.status()["state"] == "ready"))
        server.discard()
        server.reset()
        self.assertEqual(server.status()["state"], "ready")
        server.close()
        self.assertEqual(process.signals, ["term"])
        self.assertEqual(server.status()["state"], "stopped")


@unittest.skipIf(sys.platform == "win32", "POSIX executable bits")
class OrphanTests(Base):
    def record(self, **fields):
        data = {"version": 1, "pid": 4242, "port": 8080, "model": "tiny.gguf", **fields}
        self.data.mkdir(parents=True, exist_ok=True)
        (self.data / "llama-server.pid.json").write_text(json.dumps(data))

    def test_a_record_of_a_live_process_is_a_warning_and_nothing_is_killed(self):
        from unittest.mock import patch

        self.record()
        with (
            patch("os.kill", side_effect=AssertionError("must not signal")),
            patch("os.killpg", side_effect=AssertionError("must not signal")),
        ):
            server = self.build(alive=lambda pid: True)
            orphan = server.status()["orphan"]
            self.assertEqual((orphan["pid"], orphan["port"]), (4242, 8080))
            self.assertIn("Nenhum servidor", server.stop()["message"])
            self.assertEqual(
                server.forget_orphan()["message"], "Aviso esquecido. Nenhum processo foi encerrado."
            )
        self.assertIsNone(server.status()["orphan"])
        self.assertFalse((self.data / "llama-server.pid.json").exists())

    def test_a_record_of_a_dead_process_or_garbage_is_discarded_silently(self):
        self.record()
        server = self.build(alive=lambda pid: False)
        self.assertIsNone(server.status()["orphan"])
        self.assertFalse((self.data / "llama-server.pid.json").exists())
        for text in ("não é json", json.dumps({"pid": "x", "port": 1}), json.dumps([1])):
            (self.data / "llama-server.pid.json").write_text(text)
            self.assertIsNone(self.build(alive=lambda pid: True).status()["orphan"])

    def test_starting_a_server_clears_the_warning(self):
        self.record()
        process = FakeProcess()
        server = self.build(
            alive=lambda pid: True, spawn=lambda *a: process, probe=lambda *a: False, poll=0.01
        )
        self.assertIsNotNone(server.status()["orphan"])
        self.confirm(server, self.review(server))
        self.assertIsNone(server.status()["orphan"])


@REAL
class RealProcessTests(Base):
    allow_loopback = True

    def script(self, mode):
        self.binary.write_text(SCRIPT.format(python=sys.executable, mode=mode))
        self.binary.chmod(self.binary.stat().st_mode | stat.S_IXUSR)

    def real(self, mode="ok", **options):
        self.script(mode)
        options.setdefault("poll", 0.05)
        return self.build(free_port=lambda port: True, **options)

    def alive(self, pid):
        from jarvis_core.llama_server import pid_alive

        return pid_alive(pid)

    def test_a_real_process_becomes_ready_with_a_minimal_environment_and_stops_cleanly(self):
        os.environ["JARVIS_TEST_SECRET"] = "segredo"
        self.addCleanup(os.environ.pop, "JARVIS_TEST_SECRET", None)
        port = free_port()
        server = self.real(grace=2.0)
        review = self.review(server, port=port, threads=2, context=1024)
        self.assertEqual(self.confirm(server, review).state, EffectState.DISPATCHED)
        self.assertTrue(wait_for(lambda: server.status()["state"] == "ready"), server.status())
        status = server.status()
        pid = status["pid"]
        self.assertTrue(self.alive(pid))
        log = "\n".join(status["log"])
        self.assertIn('"--host", "127.0.0.1"', log)
        self.assertIn(f'"--port", "{port}"', log)
        self.assertNotIn("-ngl", log)
        env_line = next(line for line in status["log"] if line.startswith("ENV "))
        self.assertNotIn("JARVIS_TEST_SECRET", env_line)
        with urlopen(f"http://127.0.0.1:{port}/v1/models", timeout=3) as response:
            self.assertEqual(json.load(response)["data"][0]["id"], "tiny")
        self.assertEqual(self.audit(server)[0][1].state, EffectState.CONFIRMED)
        server.stop()
        self.assertTrue(wait_for(lambda: not self.alive(pid)))
        self.assertEqual(server.status()["state"], "stopped")
        self.assertTrue(wait_for(lambda: self._closed(port)))
        self.assertFalse((self.data / "llama-server.pid.json").exists())

    def _closed(self, port):
        with socket.socket() as probe:
            return probe.connect_ex(("127.0.0.1", port)) != 0

    def test_a_real_process_that_crashes_at_start_is_failed_with_its_error_output(self):
        server = self.real("crash")
        self.confirm(server, self.review(server, port=free_port()))
        self.assertTrue(wait_for(lambda: server.status()["state"] == "failed"))
        message = server.status()["message"]
        self.assertIn("código 3", message)
        self.assertIn("modelo invalido", message)
        self.assertEqual(self.audit(server)[0][1].state, EffectState.FAILED)

    def test_a_real_process_that_never_listens_is_ended_after_the_timeout(self):
        server = self.real("silent", ready_timeout=1.0, grace=1.0)
        self.confirm(server, self.review(server, port=free_port()))
        pid = server.status()["pid"]
        self.assertTrue(wait_for(lambda: server.status()["state"] == "failed", 15))
        self.assertIn("não ficou pronto", server.status()["message"])
        self.assertTrue(wait_for(lambda: not self.alive(pid), 10))

    def test_a_real_process_that_ignores_the_polite_signal_is_killed(self):
        server = self.real("stubborn", grace=0.4)
        self.confirm(server, self.review(server, port=free_port()))
        self.assertTrue(wait_for(lambda: server.status()["state"] == "ready"))
        pid = server.status()["pid"]
        server.stop()
        self.assertTrue(wait_for(lambda: not self.alive(pid), 10))
        self.assertEqual(server.status()["state"], "stopped")

    def test_a_real_process_that_dies_after_ready_is_reported_not_restarted(self):
        server = self.real("die_after_ready")
        self.confirm(server, self.review(server, port=free_port()))
        self.assertTrue(wait_for(lambda: server.status()["state"] == "ready"))
        self.assertTrue(wait_for(lambda: server.status()["state"] == "failed", 10))
        self.assertIn("encerrou sozinho (código 7)", server.status()["message"])
        states = [item[1].state for item in self.audit(server)]
        self.assertEqual(states, [EffectState.CONFIRMED, EffectState.FAILED])
        time.sleep(0.5)
        self.assertEqual(server.status()["state"], "failed", "no automatic restart")

    def test_closing_the_server_object_ends_the_process(self):
        server = self.real(grace=2.0)
        self.confirm(server, self.review(server, port=free_port()))
        self.assertTrue(wait_for(lambda: server.status()["state"] == "ready"))
        pid = server.status()["pid"]
        server.close()
        self.assertTrue(wait_for(lambda: not self.alive(pid), 10))


@unittest.skipIf(sys.platform == "win32", "POSIX executable bits")
class APITests(Base):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.process = FakeProcess()
        self.service = self.build(
            spawn=lambda *a: self.process, probe=lambda *a: True, grace=0.05, poll=0.01
        )
        registry = CapabilityRegistry()
        registry.publish(CapabilityStatus("llama_server", CapabilityState.READY))
        self.runtime = CoreRuntime(
            registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        self.runtime.register_executor("llama_server", self.service)
        self.projects = ProjectCatalog(self.root / "projetos")
        self.other = self.projects.create("Outro")
        self.server = LocalApiServer(
            self.runtime,
            registry,
            llama_server=self.service,
            backups=LocalBackupService(self.root),
            projects=self.projects,
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None, token=True, raw=False):
        body = None
        if payload is not None:
            body = json.dumps(
                payload if raw else {**payload, "project_id": self.root.name}
            ).encode()
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + self.server.token
        try:
            with urlopen(
                Request(self.server.url + path, data=body, headers=headers), timeout=5
            ) as r:
                return r.status, json.load(r)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def start_over_http(self):
        code, review = self.request(
            "/v1/llama_server/preview", {"binary": str(self.binary), "model": "tiny.gguf"}
        )
        self.assertEqual(code, 200, review)
        code, approval = self.request(
            "/v1/llama_server/proposals", {k: review[k] for k in ("request_id", "payload_hash")}
        )
        self.assertEqual(code, 201, approval)
        return approval

    def confirm(self, approval):
        return self.request(
            f"/v1/note-proposals/{approval['approval_id']}/confirm", {"token": approval["token"]}
        )

    def test_status_preview_errors_and_authentication(self):
        self.assertEqual(self.request("/v1/llama_server", token=False)[0], 401)
        code, status = self.request("/v1/llama_server")
        self.assertEqual((code, status["state"]), (200, "stopped"))
        self.assertEqual([item["name"] for item in status["models"]], ["tiny.gguf"])
        code, body = self.request(
            "/v1/llama_server/preview", {"binary": "relativo", "model": "tiny.gguf"}
        )
        self.assertEqual((code, body["error"]), (422, "invalid_llama_server_review"))
        self.assertEqual(self.request("/v1/llama_server/stop", {}, token=False)[0], 401)

    def test_start_requires_a_confirmation_and_stop_is_one_click(self):
        approval = self.start_over_http()
        self.assertEqual(
            self.request("/v1/llama_server")[1]["state"], "stopped", "nothing before confirming"
        )
        code, receipt = self.confirm(approval)
        self.assertEqual((code, receipt["state"]), (200, "dispatched"))
        self.assertTrue(wait_for(lambda: self.request("/v1/llama_server")[1]["state"] == "ready"))
        code, body = self.request("/v1/llama_server/stop", {})
        self.assertEqual(code, 200)
        self.assertIn("encerrado", body["message"])
        self.assertEqual(self.request("/v1/llama_server")[1]["state"], "stopped")

    def test_a_project_switch_revokes_a_pending_approval_but_not_a_running_server(self):
        approval = self.start_over_http()
        code, _ = self.request("/v1/projects/activate", {"project_id": self.other.id}, raw=True)
        self.assertEqual(code, 200)
        self.assertGreaterEqual(self.confirm(approval)[0], 400)
        self.assertEqual(self.request("/v1/llama_server")[1]["state"], "stopped")
        self.confirm(self.start_over_http())
        self.assertTrue(wait_for(lambda: self.request("/v1/llama_server")[1]["state"] == "ready"))
        self.request("/v1/projects/activate", {"project_id": self.root.name}, raw=True)
        self.assertEqual(self.request("/v1/llama_server")[1]["state"], "ready")

    def test_forgetting_an_orphan_warning_is_a_plain_call(self):
        code, body = self.request("/v1/llama_server/forget", {})
        self.assertEqual(code, 200)
        self.assertIn("Nenhum processo foi encerrado", body["message"])
