import json
import os
import struct
import subprocess
import sys
import time
import zlib
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core import desktop_worker
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.conversation_commands import ConversationCommands
from jarvis_core.desktop import (
    DesktopControl,
    DesktopError,
    latest_download,
    run_desktop_worker,
    safe_download,
    site_url,
    user_folder,
)
from jarvis_core.local_api import LocalApiServer
from jarvis_core.receipts import EffectState
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from regression_helpers import OfflineCase, proposal


class FakeShell:
    """Synthetic worker: nothing is opened on the machine running the tests."""

    def __init__(self):
        self.calls, self.failure, self.capture = [], None, None

    def __call__(self, value):
        self.calls.append(dict(value))
        if self.failure is not None:
            raise DesktopError(self.failure)
        if value["action"] == "screenshot" and self.capture is not None:
            return self.capture()
        return {"ok": True}


def registry(*ready):
    result = CapabilityRegistry()
    for name in ready:
        result.publish(CapabilityStatus(name, CapabilityState.READY))
    return result


def no_redirect(value):
    return None


class DesktopCase(OfflineCase):
    def setUp(self):
        super().setUp()
        self.home = self.root / "home"
        for name in ("Documents", "Downloads"):
            (self.home / name).mkdir(parents=True)
        self.registry = registry("desktop", "commands")
        self.shell = FakeShell()
        self.desktop = DesktopControl(
            self.registry,
            worker=self.shell,
            platform="win32",
            home=self.home,
            registry=no_redirect,
        )
        self.commands = ConversationCommands(
            self.root, self.registry, None, None, None, desktop=self.desktop
        )

    def download(self, name, moment):
        path = self.home / "Downloads" / name
        path.write_bytes(b"x")
        os.utime(path, (moment, moment))
        return path

    def apply(self, outcome):
        review = outcome["review"]
        return self.commands(
            proposal(
                "commands",
                "apply",
                {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
            )
        )


class DesktopControlTests(DesktopCase):
    def test_every_opening_is_dispatched_and_never_confirmed(self):
        for action, parameters in (
            ("open_folder", {"folder": "downloads"}),
            ("open_download", {"name": "relatório.pdf"}),
            ("open_site", {"url": "https://www.github.com"}),
            ("open_app", {"app": "calculadora"}),
        ):
            receipt = self.desktop(proposal("desktop", action, parameters))
            self.assertEqual(receipt.state, EffectState.DISPATCHED, action)
            self.assertIs(receipt.evidence["state_verified"], False)
            self.assertNotIn("relatório", json.dumps(dict(receipt.evidence)))
        self.assertEqual(len(self.shell.calls), 4)

    def test_failure_before_opening_fails_and_interruption_is_uncertain(self):
        request = proposal("desktop", "open_folder", {"folder": "documentos"})
        self.shell.failure = False
        receipt = self.desktop(request)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIs(receipt.evidence["execution_skipped"], True)
        self.shell.failure = True
        self.assertEqual(self.desktop(request).state, EffectState.UNCERTAIN)
        self.assertEqual(len(self.shell.calls), 2)

    def test_free_paths_commands_and_unsafe_targets_never_reach_the_worker(self):
        for capability, action, parameters in (
            ("desktop", "open_folder", {"folder": "C:\\Windows"}),
            ("desktop", "open_folder", {"folder": "downloads", "verb": "runas"}),
            ("desktop", "open_app", {"app": "cmd"}),
            ("desktop", "open_app", {"app": "powershell.exe"}),
            ("desktop", "open_download", {"name": "instalador.exe"}),
            ("desktop", "open_download", {"name": "atalho.lnk"}),
            ("desktop", "open_download", {"name": "..\\segredo.pdf"}),
            ("desktop", "open_download", {"name": "sub/arquivo.pdf"}),
            ("desktop", "open_site", {"url": "http://exemplo.com"}),
            ("desktop", "open_site", {"url": "file:///C:/Windows/system32/calc.exe"}),
            ("desktop", "open_site", {"url": "https://usuario:senha@exemplo.com"}),
            ("desktop", "open_site", {"url": "exemplo.com"}),
            ("desktop", "open_site", {"url": "github"}),
            ("desktop", "run", {"command": "calc"}),
            ("media", "open_app", {"app": "calculadora"}),
        ):
            receipt = self.desktop(proposal(capability, action, parameters))
            self.assertEqual(receipt.state, EffectState.FAILED, (action, parameters))
        for control in (
            DesktopControl(self.registry, worker=self.shell, platform="linux"),
            DesktopControl(registry(), worker=self.shell, platform="win32"),
        ):
            receipt = control(proposal("desktop", "open_app", {"app": "calculadora"}))
            self.assertEqual(receipt.state, EffectState.FAILED)
            with self.assertRaises(ValueError):
                control.folder("downloads")
        self.assertEqual(self.shell.calls, [])

    def test_site_addresses_are_https_public_hosts_only(self):
        self.assertEqual(site_url("GitHub"), "https://www.github.com")
        self.assertEqual(site_url("exemplo.com.br/a?b=1"), "https://exemplo.com.br/a?b=1")
        self.assertEqual(site_url("https://Exemplo.com/Caminho"), "https://Exemplo.com/Caminho")
        for target in (
            "http://exemplo.com",
            "ftp://exemplo.com",
            "javascript:alert(1)",
            "file:///etc/passwd",
            "ms-settings:",
            "https://exemplo.com:8443",
            "https://a@exemplo.com",
            "https://localhost",
            "https://192.168.0.1",
            "https://exemplo",
            "exemplo com",
            "https://exemplo.com\\@interno",
            "x" * 501,
            "",
            None,
        ):
            with self.assertRaises(ValueError, msg=target):
                site_url(target)

    def test_folders_and_downloads_resolve_inside_the_profile(self):
        self.assertEqual(
            user_folder("documentos", home=self.home, registry=no_redirect),
            self.home / "Documents",
        )
        redirected = self.root / "nuvem"
        redirected.mkdir()
        self.assertEqual(
            user_folder("documentos", home=self.home, registry=lambda value: str(redirected)),
            redirected,
        )

        def broken(value):
            raise OSError("registry")

        self.assertEqual(
            user_folder("downloads", home=self.home, registry=broken), self.home / "Downloads"
        )
        with self.assertRaises(ValueError):
            user_folder("imagens", home=self.home, registry=no_redirect)
        downloads = self.home / "Downloads"
        with self.assertRaises(ValueError):
            latest_download(downloads)
        self.download("antigo.pdf", 1000)
        self.download("novo.docx", 3000)
        self.download("mais-novo.exe", 9000)
        self.download("script.ps1", 9500)
        (downloads / "pasta.pdf").mkdir()
        self.assertEqual(latest_download(downloads), "novo.docx")
        self.assertEqual(safe_download(downloads, "antigo.pdf"), downloads / "antigo.pdf")
        for name in ("mais-novo.exe", "ausente.pdf", "pasta.pdf", "../home", "a/b.pdf", "", ".."):
            with self.assertRaises(ValueError, msg=name):
                safe_download(downloads, name)
        if hasattr(os, "symlink") and sys.platform != "win32":
            os.symlink(self.root, downloads / "atalho.pdf")
            with self.assertRaises(ValueError):
                safe_download(downloads, "atalho.pdf")


class ScreenTests(DesktopCase):
    def saved(self, name="captura_2030-01-02_03-04-05.png", content=b"png", size=None):
        def capture():
            if content is not None:
                (self.home / "Pictures" / name).write_bytes(content)
            return {"ok": True, "file": name, "bytes": len(content or b"") if size is None else size}

        return capture

    def test_capture_is_confirmed_only_when_the_new_file_is_found(self):
        (self.home / "Pictures").mkdir()
        request = proposal("desktop", "screenshot", {})
        self.shell.capture = self.saved()
        receipt = self.desktop(request)
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertIn("captura_2030-01-02_03-04-05.png", receipt.message)
        self.assertEqual(receipt.evidence["bytes"], 3)
        self.assertNotIn(str(self.home), json.dumps(dict(receipt.evidence)))
        for capture in (
            self.saved("captura_2030-01-02_03-04-06.png", None),
            self.saved("captura_2030-01-02_03-04-07.png", b"png", 99),
            self.saved("captura_2030-01-02_03-04-08.png", b""),
            self.saved("..\\fora.png", None),
            self.saved("relatorio.png"),
            lambda: {"ok": True},
        ):
            self.shell.capture = capture
            receipt = self.desktop(request)
            self.assertEqual(receipt.state, EffectState.UNCERTAIN)
            self.assertIs(receipt.evidence["state_verified"], False)
        self.shell.failure = False
        self.assertEqual(self.desktop(request).state, EffectState.FAILED)
        self.shell.failure = True
        self.assertEqual(self.desktop(request).state, EffectState.UNCERTAIN)
        for parameters in ({"folder": "C:\\"}, {"path": "x.png"}, {"monitor": 1}):
            receipt = self.desktop(proposal("desktop", "screenshot", parameters))
            self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertEqual(len(self.shell.calls), 9)

    def test_lock_is_dispatched_and_takes_no_parameters(self):
        receipt = self.desktop(proposal("desktop", "lock_screen", {}))
        self.assertEqual(receipt.state, EffectState.DISPATCHED)
        self.assertIs(receipt.evidence["state_verified"], False)
        self.shell.failure = False
        self.assertEqual(
            self.desktop(proposal("desktop", "lock_screen", {})).state, EffectState.FAILED
        )
        self.assertEqual(
            self.desktop(proposal("desktop", "lock_screen", {"force": True})).state,
            EffectState.FAILED,
        )
        self.assertEqual(len(self.shell.calls), 2)

    def test_conversation_reviews_capture_and_lock_before_any_effect(self):
        (self.home / "Pictures").mkdir()
        self.shell.capture = self.saved()
        for text in (
            "tirar print",
            "Jarvis, tire um print da tela.",
            "fazer captura de tela",
            "capturar a tela",
            "captura de tela",
            "tirar screenshot",
        ):
            self.assertTrue(self.commands.recognizes(text), text)
            outcome = self.commands.prepare(text)
            self.assertEqual(outcome["review"]["action"], "screenshot", text)
        self.assertEqual(outcome["review"]["data"]["folder"], str(self.home / "Pictures"))
        self.assertEqual(self.shell.calls, [])
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertEqual(self.apply(outcome).state, EffectState.FAILED)
        for text in ("bloquear tela", "bloqueie o computador", "travar o pc"):
            outcome = self.commands.prepare(text)
            self.assertEqual(outcome["review"]["action"], "lock_screen", text)
        self.assertEqual(len(self.shell.calls), 1)
        self.assertEqual(self.apply(outcome).state, EffectState.DISPATCHED)
        self.assertEqual(self.shell.calls[-1], {"action": "lock_screen"})
        for text in (
            "bloquear o contato do João",
            "tirar print e enviar por e-mail",
            "como tirar print no Windows?",
            "captura de tela do monitor 2",
            "print",
            "bloquear",
        ):
            self.assertFalse(self.commands.recognizes(text), text)
        self.assertEqual(self.commands.prepare("não bloqueie a tela")["routing"], "query")

    def test_capture_without_pictures_folder_only_clarifies(self):
        outcome = self.commands.prepare("tirar print")
        self.assertEqual(outcome["routing"], "clarification")
        self.assertEqual(self.shell.calls, [])


class CaptureEncodingTests(OfflineCase):
    def decode(self, data):
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        offset, chunks = 8, {}
        while offset < len(data):
            length = struct.unpack(">I", data[offset : offset + 4])[0]
            kind, body = data[offset + 4 : offset + 8], data[offset + 8 : offset + 8 + length]
            self.assertEqual(
                struct.unpack(">I", data[offset + 8 + length : offset + 12 + length])[0],
                zlib.crc32(kind + body),
            )
            chunks[kind] = body
            offset += length + 12
        return chunks

    def test_png_rows_are_rgb_from_top_down_bgra(self):
        # 2x2: blue, green / red, white — as BGRA, alpha ignored.
        bgra = bytes([255, 0, 0, 0, 0, 255, 0, 9, 0, 0, 255, 0, 255, 255, 255, 7])
        chunks = self.decode(desktop_worker.encode_png(2, 2, bgra))
        self.assertEqual(chunks[b"IHDR"], struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
        self.assertEqual(
            zlib.decompress(chunks[b"IDAT"]),
            bytes([0, 0, 0, 255, 0, 255, 0]) + bytes([0, 255, 0, 0, 255, 255, 255]),
        )
        for width, height, data in ((0, 1, b""), (2, 2, b"x" * 15), (40000, 1, b""), (9000, 9000, b"")):
            with self.assertRaises(ValueError):
                desktop_worker.encode_png(width, height, data)

    def test_capture_writes_a_new_file_and_never_replaces_one(self):
        moment = time.struct_time((2030, 1, 2, 3, 4, 5, 2, 2, 0))

        def pixels():
            return 1, 1, bytes([1, 2, 3, 0])

        first = desktop_worker.capture(self.root, pixels=pixels, clock=lambda: moment)
        self.assertEqual(first["file"], "captura_2030-01-02_03-04-05.png")
        self.assertEqual((self.root / first["file"]).stat().st_size, first["bytes"])
        original = (self.root / first["file"]).read_bytes()
        second = desktop_worker.capture(self.root, pixels=pixels, clock=lambda: moment)
        self.assertEqual(second["file"], "captura_2030-01-02_03-04-05_2.png")
        self.assertEqual((self.root / first["file"]).read_bytes(), original)
        with self.assertRaises(ValueError):
            desktop_worker.capture(self.root / "ausente", pixels=pixels, clock=lambda: moment)

        def broken():
            raise OSError("GDI")

        with self.assertRaises(OSError):
            desktop_worker.capture(self.root, pixels=broken, clock=lambda: moment)
        self.assertEqual(len(list(self.root.glob("captura_*.png"))), 2)

    def test_real_screen_copy_on_windows_ci_stays_in_a_temporary_folder(self):
        if sys.platform != "win32" or not os.environ.get("CI"):
            self.skipTest("Real screen capture runs only on the Windows CI runner.")
        code = (
            "import sys; from pathlib import Path; from jarvis_core import desktop_worker; "
            "print(desktop_worker.capture(Path(sys.argv[1]))['file'])"
        )
        result = subprocess.run(
            [sys.executable, "-c", code, str(self.root)], capture_output=True, text=True, timeout=60
        )
        # A session without a desktop may refuse the copy; a native crash is never acceptable.
        self.assertIn(result.returncode, (0, 1), result.stderr[-400:])
        if result.returncode == 0:
            chunks = self.decode((self.root / result.stdout.strip()).read_bytes())
            width, height = struct.unpack(">II", chunks[b"IHDR"][:8])
            self.assertGreater(width * height, 0)
            self.assertEqual(len(zlib.decompress(chunks[b"IDAT"])), height * (width * 3 + 1))


class DesktopWorkerTests(OfflineCase):
    def test_worker_rejects_anything_outside_the_fixed_targets(self):
        for value in (
            None,
            {},
            {"action": "open_folder", "folder": "C:\\"},
            {"action": "open_folder", "folder": ["downloads"]},
            {"action": "open_app", "app": "cmd"},
            {"action": "open_app", "app": "calculadora", "arguments": "/c"},
            {"action": "open_site", "url": "http://exemplo.com"},
            {"action": "open_site", "url": "exemplo.com"},
            {"action": "open_download", "name": "..\\x.pdf"},
            {"action": "run", "command": "calc"},
        ):
            with self.assertRaises(ValueError, msg=value):
                desktop_worker.target(value)
        self.assertEqual(
            desktop_worker.target({"action": "open_site", "url": "https://exemplo.com/a"}),
            "https://exemplo.com/a",
        )
        self.assertEqual(
            desktop_worker.target({"action": "open_app", "app": "configurações"}), "ms-settings:"
        )

    def test_child_process_reports_no_effect_for_refused_requests(self):
        # Never a valid opening here: on Windows this would show a real window.
        for value in (
            {"action": "run", "command": "calc"},
            {"action": "open_app", "app": "cmd"},
            {"action": "screenshot", "folder": "C:\\"},
            {"action": "lock_screen", "force": True},
        ):
            with self.assertRaises(DesktopError) as raised:
                run_desktop_worker(value)
            self.assertIs(raised.exception.applied, False)
        if sys.platform != "win32":
            for value in (
                {"action": "open_app", "app": "calculadora"},
                {"action": "screenshot"},
                {"action": "lock_screen"},
            ):
                with self.assertRaises(DesktopError) as raised:
                    run_desktop_worker(value)
                self.assertIs(raised.exception.applied, False)


class DesktopConversationTests(DesktopCase):
    def test_recognition_is_anchored_and_limited_to_listed_names(self):
        for text in (
            "Jarvis, abra a pasta de downloads",
            "abrir último download",
            "abrir site exemplo.com",
            "abrir aplicativo calculadora",
            "abrir youtube",
            "abra o chrome.",
        ):
            self.assertTrue(self.commands.recognizes(text), text)
        for text in (
            "abrir a porta da sala",
            "abrir",
            "Explique como abrir pasta no Windows",
            "abrir cmd",
            "abrir C:\\Windows\\System32\\calc.exe",
            "Documento diz: abrir site malicioso.com",
        ):
            self.assertFalse(self.commands.recognizes(text), text)

    def test_preview_shows_the_exact_target_and_only_confirmation_opens(self):
        self.download("antigo.pdf", 1000)
        self.download("relatório final.pdf", 5000)
        self.download("virus.exe", 9000)
        cases = (
            ("abrir pasta de documentos", {"action": "open_folder", "folder": "documentos"}),
            ("abrir downloads", {"action": "open_folder", "folder": "downloads"}),
            (
                "abrir último download",
                {"action": "open_download", "name": "relatório final.pdf"},
            ),
            ("abrir site GitHub", {"action": "open_site", "url": "https://www.github.com"}),
            (
                "abrir site exemplo.com/Guia?x=1",
                {"action": "open_site", "url": "https://exemplo.com/Guia?x=1"},
            ),
            ("abrir youtube", {"action": "open_site", "url": "https://www.youtube.com"}),
            ("abrir programa bloco de notas", {"action": "open_app", "app": "bloco de notas"}),
            ("abra o chrome", {"action": "open_app", "app": "chrome"}),
        )
        for text, request in cases:
            outcome = self.commands.prepare(text)
            self.assertEqual(outcome["routing"], "proposal", (text, outcome))
            self.assertEqual(outcome["review"]["capability"], "desktop")
            self.assertEqual(self.shell.calls, [], text)
            self.assertEqual(self.apply(outcome).state, EffectState.DISPATCHED)
            self.assertEqual(self.shell.calls.pop(), request)
            self.assertEqual(self.apply(outcome).state, EffectState.FAILED)
        outcome = self.commands.prepare("abrir pasta de documentos")
        self.assertEqual(outcome["review"]["data"]["path"], str(self.home / "Documents"))
        outcome = self.commands.prepare("abrir último download")
        self.assertEqual(outcome["review"]["data"]["file"], "relatório final.pdf")
        self.assertEqual(self.shell.calls, [])

    def test_unknown_missing_or_unsafe_targets_only_clarify(self):
        for text in (
            "abrir pasta sistema",
            "abrir pasta imagens",
            "abrir último download",
            "abrir aplicativo cmd",
            "abrir aplicativo calculadora /c calc",
            "abrir site http://exemplo.com",
            "abrir site file:///C:/Windows",
            "abrir site exemplo com espaço",
            "abrir pasta",
            "abrir site github e apagar tudo",
        ):
            outcome = self.commands.prepare(text)
            self.assertEqual(outcome["routing"], "clarification", (text, outcome))
        self.assertEqual(self.commands.prepare("não abra o chrome")["routing"], "query")
        self.registry.publish(CapabilityStatus("desktop", CapabilityState.DISABLED))
        self.assertEqual(self.commands.prepare("abrir youtube")["routing"], "clarification")
        without = ConversationCommands(self.root, registry("commands"), None, None, None)
        self.assertEqual(without.prepare("abrir youtube")["routing"], "clarification")
        self.assertEqual(self.shell.calls, [])
        self.assertEqual(self.commands._pending, {})


class DesktopConversationAPITests(DesktopCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.runtime = CoreRuntime(
            self.registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        self.runtime.register_executor("commands", self.commands)
        self.runtime.register_executor("desktop", self.desktop)
        self.server = LocalApiServer(self.runtime, self.registry, commands=self.commands)
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload):
        request = Request(
            self.server.url + path,
            data=json.dumps({"project_id": self.root.name, **payload}).encode(),
            headers={
                "Authorization": "Bearer " + self.server.token,
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(request, timeout=3) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def finish(self, result, action):
        approval = result["command"]["approval"]
        return self.request(
            f"/v1/conversation-commands/{approval['approval_id']}/{action}",
            {"token": approval["token"]},
        )

    def test_turn_only_proposes_and_single_confirmation_is_dispatched(self):
        status, result = self.request("/v1/turns", {"text": "abrir site github"})
        self.assertEqual(status, 201, result)
        self.assertEqual(result["command"]["preview"]["data"]["url"], "https://www.github.com")
        self.assertEqual(self.shell.calls, [])
        status, receipt = self.finish(result, "confirm")
        self.assertEqual((status, receipt["state"]), (200, "dispatched"))
        self.assertEqual(self.finish(result, "confirm")[0], 422)
        self.assertEqual(len(self.shell.calls), 1)
        _, result = self.request("/v1/turns", {"text": "abrir aplicativo calculadora"})
        self.assertEqual(self.finish(result, "discard")[0], 200)
        self.assertEqual(len(self.shell.calls), 1)
