import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis_core import desktop_worker
from jarvis_core.receipts import EffectState
from regression_helpers import proposal
from test_desktop import DesktopCase


class BrightnessClipboardConversationTests(DesktopCase):
    def test_brightness_is_reviewed_then_dispatched_never_confirmed(self):
        for text, level in (
            ("defina o brilho para 40", 40),
            ("ajuste o brilho da tela em 80%", 80),
            ("coloque o brilho a 0", 0),
            ("Jarvis, ajustar brilho para 100 por cento.", 100),
        ):
            self.assertTrue(self.commands.recognizes(text), text)
            outcome = self.commands.prepare(text)
            self.assertEqual(outcome["review"]["action"], "set_brightness", text)
            self.assertEqual(outcome["review"]["data"]["level"], level)
        self.assertEqual(self.shell.calls, [])
        receipt = self.apply(outcome)
        self.assertEqual(receipt.state, EffectState.DISPATCHED)
        self.assertIs(receipt.evidence["state_verified"], False)
        self.assertEqual(self.shell.calls[-1], {"action": "set_brightness", "level": 100})
        self.assertEqual(self.apply(outcome).state, EffectState.FAILED)

    def test_brightness_out_of_range_or_chatty_is_not_a_command(self):
        self.assertFalse(self.commands.recognizes("o brilho do sol"))
        self.assertFalse(self.commands.recognizes("defina o brilho"))
        self.assertFalse(self.commands.recognizes("como ajustar o brilho para 50 no notebook?"))
        for text in ("defina o brilho para 101", "defina o brilho para 999"):
            try:
                outcome = self.commands.prepare(text)
            except ValueError:
                continue
            self.assertNotEqual(outcome.get("review", {}).get("action"), "set_brightness", text)
        self.assertEqual(self.shell.calls, [])

    def test_clipboard_set_copies_only_the_typed_text_after_review(self):
        outcome = self.commands.prepare(
            "copie para a área de transferência: reunião às 15h, sala 2"
        )
        self.assertEqual(outcome["review"]["action"], "clipboard_set")
        self.assertEqual(outcome["review"]["data"]["text"], "reunião às 15h, sala 2")
        self.assertEqual(self.shell.calls, [])
        receipt = self.apply(outcome)
        self.assertEqual(receipt.state, EffectState.DISPATCHED)
        self.assertNotIn("reunião", receipt.message)
        self.assertNotIn("reunião", str(receipt.evidence))
        self.assertEqual(
            self.shell.calls[-1], {"action": "clipboard_set", "text": "reunião às 15h, sala 2"}
        )

    def test_clipboard_clear_and_no_reading_command(self):
        outcome = self.commands.prepare("limpar a área de transferência")
        self.assertEqual(outcome["review"]["action"], "clipboard_clear")
        self.assertEqual(self.apply(outcome).state, EffectState.DISPATCHED)
        self.assertEqual(self.shell.calls[-1], {"action": "clipboard_clear"})
        for text in (
            "ler a área de transferência",
            "o que tem na área de transferência",
            "cole o que copiei",
        ):
            self.assertFalse(self.commands.recognizes(text), text)

    def test_clipboard_text_limits(self):
        too_long = "x" * 501
        try:
            outcome = self.commands.prepare(f"copie para a área de transferência: {too_long}")
        except ValueError:
            outcome = {}
        self.assertNotEqual(outcome.get("review", {}).get("action"), "clipboard_set")
        self.assertFalse(self.commands.recognizes("copie para a área de transferência:"))
        self.assertEqual(self.shell.calls, [])

    def test_desktop_rejects_bad_parameters_without_calling_the_worker(self):
        for action, parameters in (
            ("set_brightness", {"level": 101}),
            ("set_brightness", {"level": -1}),
            ("set_brightness", {"level": True}),
            ("set_brightness", {"level": "50"}),
            ("set_brightness", {}),
            ("set_brightness", {"level": 5, "x": 1}),
            ("clipboard_set", {"text": ""}),
            ("clipboard_set", {"text": "x" * 501}),
            ("clipboard_set", {"text": "a\x00b"}),
            ("clipboard_set", {"text": 3}),
            ("clipboard_clear", {"force": True}),
        ):
            self.assertEqual(
                self.desktop(proposal("desktop", action, parameters)).state,
                EffectState.FAILED,
                (action, parameters),
            )
        self.assertEqual(self.shell.calls, [])


class WorkerTests(unittest.TestCase):
    def runner(self, code=0):
        calls = []

        def run(command, **options):
            calls.append((command, options))
            return SimpleNamespace(returncode=code, stdout=b"")

        return calls, run

    def test_brightness_script_gets_only_an_integer(self):
        calls, run = self.runner()
        desktop_worker.set_brightness(35, run=run, system_root="C:\\Windows")
        command, options = calls[0]
        self.assertTrue(command[0].endswith("powershell.exe"))
        self.assertIn("Brightness=[byte]35", command[-1])
        self.assertFalse(options["shell"])
        for bad in (-1, 101, True, "5", 5.0):
            with self.assertRaises(ValueError):
                desktop_worker.set_brightness(bad, run=run)
        self.assertEqual(len(calls), 1)
        _, failing = self.runner(1)
        with self.assertRaises(OSError):
            desktop_worker.set_brightness(10, run=failing)
        self.assertFalse(desktop_worker._STATE["applied"])

    def test_clipboard_text_goes_on_stdin_not_in_the_command(self):
        calls, run = self.runner()
        secret = "senha'; Remove-Item C:\\ -Recurse #"
        desktop_worker.clipboard_set(secret, run=run, system_root="C:\\Windows")
        command, options = calls[0]
        self.assertNotIn("senha", " ".join(command))
        self.assertEqual(options["input"], secret.encode("utf-8"))
        for bad in ("", "x" * 501, "a\x00b", 7):
            with self.assertRaises(ValueError):
                desktop_worker.clipboard_set(bad, run=run)
        desktop_worker.clipboard_clear(run=run, system_root="C:\\Windows")
        self.assertIn("Set-Clipboard -Value $null", calls[1][0][-1])

    def test_operate_routes_only_exact_shapes(self):
        with (
            mock.patch.object(desktop_worker.sys, "platform", "win32"),
            mock.patch.object(
                desktop_worker, "set_brightness", return_value={"ok": True}
            ) as brightness,
            mock.patch.object(desktop_worker, "clipboard_set", return_value={"ok": True}) as copy,
            mock.patch.object(
                desktop_worker, "clipboard_clear", return_value={"ok": True}
            ) as clear,
        ):
            self.assertEqual(
                desktop_worker.operate({"action": "set_brightness", "level": 20}), {"ok": True}
            )
            self.assertEqual(desktop_worker.operate({"action": "clipboard_clear"}), {"ok": True})
            self.assertEqual(
                desktop_worker.operate({"action": "clipboard_set", "text": "oi"}), {"ok": True}
            )
            brightness.assert_called_once_with(20)
            copy.assert_called_once_with("oi")
            clear.assert_called_once_with()
            for bad in (
                {"action": "set_brightness"},
                {"action": "clipboard_set", "text": "x", "x": 1},
                {"action": "clipboard_clear", "force": True},
            ):
                with self.assertRaises(ValueError):
                    desktop_worker.operate(bad)
            self.assertEqual((brightness.call_count, copy.call_count, clear.call_count), (1, 1, 1))


if __name__ == "__main__":
    unittest.main()
