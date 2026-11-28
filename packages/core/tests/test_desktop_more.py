"""Phase 15.6: close Store apps, open from the Start menu and choose the browser (offline)."""

import json
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

from jarvis_core import desktop_more, desktop_worker
from jarvis_core.receipts import EffectState
from regression_helpers import proposal
from test_desktop import DesktopCase

ENTRIES = [
    {"Name": "Spotify", "AppID": "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"},
    {"Name": "Calculadora", "AppID": "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"},
    {
        "Name": "Notepad++",
        "AppID": "{6D809377-6AF0-444B-8957-A3773F02200E}\\Notepad++\\notepad++.exe",
    },
    {"Name": "Prompt de Comando", "AppID": "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\cmd.exe"},
    {
        "Name": "Windows PowerShell",
        "AppID": "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe",
    },
    {"Name": "Terminal", "AppID": "Microsoft.WindowsTerminal_8wekyb3d8bbwe!App"},
    {"Name": "Editor do Registro", "AppID": "{F38BF404-1D43-42F2-9305-67DE0B28FC23}\\regedit.exe"},
    {"Name": "Desinstalar Foo", "AppID": "C:\\Program Files\\Foo\\unins000.exe"},
    {"Name": "Spotify Lite", "AppID": "Spotify.Lite!App"},
    {"Name": "Malicioso", "AppID": "..\\..\\x"},
]


class PureTests(DesktopCase):
    def test_start_matches_prefer_exact_names_and_drop_shells_and_consoles(self):
        matches, exact = desktop_more.start_matches(ENTRIES, "spotify")
        self.assertTrue(exact)
        self.assertEqual([item["name"] for item in matches], ["Spotify"])
        for blocked in (
            "prompt de comando",
            "windows powershell",
            "terminal",
            "editor do registro",
            "desinstalar foo",
        ):
            with self.subTest(blocked=blocked):
                self.assertEqual(desktop_more.start_matches(ENTRIES, blocked)[0], [])
        partial, exact = desktop_more.start_matches(ENTRIES, "spot")
        self.assertFalse(exact)
        self.assertEqual({item["name"] for item in partial}, {"Spotify", "Spotify Lite"})
        self.assertEqual(desktop_more.start_matches(ENTRIES, "malicioso")[0], [])

    def test_only_quote_free_https_addresses_become_a_browser_argument(self):
        self.assertEqual(
            desktop_more.url_argument("https://github.com/a?b=1"), "https://github.com/a?b=1"
        )
        for bad in (
            'https://a.com/"x',
            "https://a.com/ --flag",
            "http://a.com",
            "https://a.com/^x",
            3,
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                desktop_more.url_argument(bad)

    def test_packaged_windows_are_frames_hosting_the_app_and_close_is_graceful(self):
        frames = {"ApplicationFrameHost.exe": [1, 2], "CalculatorApp.exe": []}
        children = {1: {"calculatorapp.exe"}, 2: {"systemsettings.exe"}}
        posted, marks = [], []

        def windows(image):
            return list(frames.get(image, []))

        def post(hwnd):
            posted.append(hwnd)
            frames["ApplicationFrameHost.exe"].remove(hwnd)

        result = desktop_more.close_packaged(
            "CalculatorApp.exe",
            windows=windows,
            post=post,
            sleep=lambda _: None,
            children=lambda hwnd: children.get(hwnd, set()),
            mark=lambda: marks.append(1),
        )
        self.assertEqual(posted, [1], "the Settings frame is left alone")
        self.assertEqual(result, {"ok": True, "windows": 1, "remaining": 0})
        self.assertEqual(marks, [1])
        none = desktop_more.close_packaged(
            "WindowsCamera.exe",
            windows=windows,
            post=post,
            sleep=lambda _: None,
            children=lambda _: set(),
        )
        self.assertEqual(none["windows"], 0)

    def test_start_apps_runs_the_fixed_powershell_command(self):
        calls = []

        def run(command, **options):
            calls.append((command, options))
            return SimpleNamespace(returncode=0, stdout=json.dumps(ENTRIES[0]).encode())

        self.assertEqual(desktop_more.start_apps(run=run, system_root="C:\\Windows"), [ENTRIES[0]])
        command, options = calls[0]
        self.assertTrue(command[0].endswith("powershell.exe"))
        self.assertIn("System32", command[0])
        self.assertEqual(
            command[-1], "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"
        )
        self.assertFalse(options.get("shell"))
        with self.assertRaises(OSError):
            desktop_more.start_apps(run=lambda *a, **k: SimpleNamespace(returncode=1, stdout=b""))
        self.assertIs(subprocess.run, subprocess.run)


class ConversationTests(DesktopCase):
    def setUp(self):
        super().setUp()
        original = self.shell.__class__.__call__

        def call(shell, value):
            if value["action"] == "find_start_app":
                shell.calls.append(dict(value))
                matches, exact = desktop_more.start_matches(ENTRIES, value["name"])
                return {"ok": True, "matches": matches, "exact": exact}
            if value["action"] == "close_packaged":
                shell.calls.append(dict(value))
                return {"ok": True, "windows": 1, "remaining": 0}
            return original(shell, value)

        self.shell.__class__.__call__ = call
        self.addCleanup(setattr, self.shell.__class__, "__call__", original)

    def test_start_menu_opening_is_reviewed_and_bound_to_the_app_id(self):
        for text in ("abrir no menu iniciar Spotify", "Jarvis, abra o Spotify pelo menu iniciar."):
            self.assertTrue(self.commands.recognizes(text), text)
            outcome = self.commands.prepare(text)
            self.assertEqual(outcome["routing"], "proposal", outcome)
            self.assertEqual(outcome["review"]["action"], "open_start_app")
            self.assertEqual(outcome["review"]["data"]["target"], ENTRIES[0]["AppID"])
        opened = [call for call in self.shell.calls if call["action"] == "open_start_app"]
        self.assertEqual(opened, [], "reviewing opens nothing")
        receipt = self.apply(outcome)
        self.assertEqual(receipt.state, EffectState.DISPATCHED)
        self.assertEqual(
            self.shell.calls[-1],
            {"action": "open_start_app", "app_id": ENTRIES[0]["AppID"], "name": "Spotify"},
        )
        for text in (
            "abrir no menu iniciar prompt de comando",
            "abrir no menu iniciar spot",
            "abrir no menu iniciar xyz",
        ):
            with self.subTest(text=text):
                self.assertEqual(self.commands.prepare(text)["routing"], "clarification")

    def test_site_in_a_chosen_browser_and_store_app_closing(self):
        outcome = self.commands.prepare("abrir site github no firefox")
        self.assertEqual(outcome["review"]["action"], "open_site_in")
        self.assertEqual(outcome["review"]["data"]["browser"], "Mozilla Firefox")
        self.assertEqual(self.apply(outcome).state, EffectState.DISPATCHED)
        self.assertEqual(
            self.shell.calls[-1],
            {"action": "open_site_in", "url": "https://www.github.com", "browser": "firefox"},
        )
        self.assertEqual(
            self.commands.prepare("abrir site github no safari")["routing"], "clarification"
        )
        outcome = self.commands.prepare("fechar aplicativo calculadora")
        self.assertEqual(outcome["review"]["action"], "close_packaged")
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)

    def test_the_executor_refuses_anything_outside_the_lists(self):
        for action, parameters in (
            ("close_packaged", {"app": "explorador de arquivos"}),
            ("open_start_app", {"app_id": "..\\x", "name": "x"}),
            ("open_site_in", {"url": "https://www.github.com", "browser": "safari"}),
            ("open_site_in", {"url": 'https://a.com/"--x', "browser": "chrome"}),
        ):
            with self.subTest(action=action, parameters=parameters):
                receipt = self.desktop(proposal("desktop", action, parameters))
                self.assertEqual(receipt.state, EffectState.FAILED)


class WorkerTests(DesktopCase):
    def test_worker_revalidates_and_opens_only_the_found_entry(self):
        opened = []
        with (
            patch.object(desktop_worker.sys, "platform", "win32"),
            patch.object(desktop_worker, "start_apps", return_value=ENTRIES),
            patch.object(
                desktop_worker.os, "startfile", create=True, side_effect=lambda *a: opened.append(a)
            ),
        ):
            value = {"action": "open_start_app", "app_id": ENTRIES[0]["AppID"], "name": "Spotify"}
            self.assertEqual(desktop_worker.operate(value), {"ok": True})
            self.assertEqual(opened[-1], ("shell:AppsFolder\\" + ENTRIES[0]["AppID"],))
            with self.assertRaises(ValueError):
                desktop_worker.operate({**value, "app_id": ENTRIES[8]["AppID"]})
            with self.assertRaises(ValueError):
                desktop_worker.operate(
                    {
                        "action": "open_start_app",
                        "app_id": ENTRIES[3]["AppID"],
                        "name": "Prompt de Comando",
                    }
                )
            site = {"action": "open_site_in", "url": "https://www.github.com", "browser": "edge"}
            self.assertEqual(desktop_worker.operate(site), {"ok": True})
            self.assertEqual(opened[-1], ("msedge.exe", "open", "https://www.github.com"))
            found = desktop_worker.operate({"action": "find_start_app", "name": "spotify"})
            self.assertEqual(found["matches"][0]["name"], "Spotify")
