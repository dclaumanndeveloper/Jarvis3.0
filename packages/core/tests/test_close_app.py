from unittest.mock import patch

from jarvis_core import desktop_worker
from jarvis_core.desktop import CLOSABLE, DesktopError
from jarvis_core.receipts import EffectState
from regression_helpers import proposal
from test_desktop import DesktopCase


class CloseReceiptTests(DesktopCase):
    def close(self, **result):
        self.shell.closing = result
        return self.desktop(proposal("desktop", "close_app", {"app": "chrome"}))

    def setUp(self):
        super().setUp()
        self.shell.closing = {"windows": 1, "remaining": 0}
        original = self.shell.__class__.__call__

        def call(shell, value):
            if value["action"] == "close_app":
                shell.calls.append(dict(value))
                if shell.failure is not None:
                    raise DesktopError(shell.failure)
                return {"ok": True, **shell.closing}
            return original(shell, value)

        self.shell.__class__.__call__ = call
        self.addCleanup(setattr, self.shell.__class__, "__call__", original)

    def test_receipts_distinguish_nothing_open_closed_and_still_open(self):
        receipt = self.close(windows=0, remaining=0)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIs(receipt.evidence["execution_skipped"], True)
        receipt = self.close(windows=3, remaining=0)
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertIs(receipt.evidence["state_verified"], True)
        receipt = self.close(windows=3, remaining=1)
        self.assertEqual(receipt.state, EffectState.DISPATCHED)
        self.assertIs(receipt.evidence["state_verified"], False)
        self.assertIn("1 ainda aberta", receipt.message)
        for bad in ({"windows": "3", "remaining": 0}, {"windows": 1, "remaining": 2}, {}):
            self.assertEqual(self.close(**bad).state, EffectState.UNCERTAIN, bad)

    def test_only_listed_apps_with_exact_parameters_reach_the_worker(self):
        for parameters in (
            {"app": "explorador de arquivos"},
            {"app": "calculadora"},
            {"app": "chrome", "force": True},
            {"app": "notepad.exe"},
            {},
        ):
            receipt = self.desktop(proposal("desktop", "close_app", parameters))
            self.assertEqual(receipt.state, EffectState.FAILED, parameters)
        self.assertEqual(self.shell.calls, [])
        self.assertEqual(set(CLOSABLE), {"bloco de notas", "chrome", "edge"})

    def test_interrupted_close_is_uncertain_and_never_retried(self):
        self.shell.failure = True
        receipt = self.desktop(proposal("desktop", "close_app", {"app": "edge"}))
        self.assertEqual(receipt.state, EffectState.UNCERTAIN)
        self.assertEqual(len(self.shell.calls), 1)
        self.shell.failure = False
        self.assertEqual(
            self.desktop(proposal("desktop", "close_app", {"app": "edge"})).state,
            EffectState.FAILED,
        )

    def test_conversation_reviews_the_close_and_explains_the_effect(self):
        for text in (
            "fechar aplicativo chrome",
            "Jarvis, feche o aplicativo bloco de notas.",
            "feche o app edge",
            "fechar o programa do chrome",
        ):
            self.assertTrue(self.commands.recognizes(text), text)
            outcome = self.commands.prepare(text)
            self.assertEqual(outcome["routing"], "proposal", (text, outcome))
            self.assertEqual(outcome["review"]["action"], "close_app")
        self.assertIn("nada é forçado", outcome["review"]["data"]["effect"])
        self.assertEqual(self.shell.calls, [])
        self.shell.closing = {"windows": 2, "remaining": 0}
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertEqual(self.shell.calls, [{"action": "close_app", "app": "chrome"}])
        self.assertEqual(self.apply(outcome).state, EffectState.FAILED)
        for text in ("fechar aplicativo explorador de arquivos", "fechar aplicativo explorer", "fechar aplicativo"):
            self.assertEqual(self.commands.prepare(text)["routing"], "clarification", text)
        for text in ("como fechar o chrome?", "fechar a porta", "feche"):
            self.assertFalse(self.commands.recognizes(text), text)
        self.assertEqual(self.commands.prepare("não feche o aplicativo chrome")["routing"], "query")

    def test_closing_is_never_offered_by_undo(self):
        self.shell.closing = {"windows": 1, "remaining": 0}
        self.apply(self.commands.prepare("fechar aplicativo chrome"))
        self.assertIn("Não há ação recente", self.commands.prepare("desfazer")["message"])


class CloseWorkerTests(DesktopCase):
    def setUp(self):
        super().setUp()
        desktop_worker._STATE["applied"] = False

    def test_windows_receive_a_close_request_and_remaining_ones_are_counted(self):
        open_windows, posted = [101, 102, 103], []

        def windows(image):
            self.assertEqual(image, "chrome.exe")
            return list(open_windows)

        def post(hwnd):
            posted.append(hwnd)
            if hwnd != 103:  # one window keeps asking the user to save
                open_windows.remove(hwnd)
            return True

        result = desktop_worker.close_app(
            "chrome.exe", windows=windows, post=post, sleep=lambda _: None, polls=2
        )
        self.assertEqual(result, {"ok": True, "windows": 3, "remaining": 1})
        self.assertEqual(posted, [101, 102, 103])
        self.assertIs(desktop_worker._STATE["applied"], True)

    def test_nothing_open_posts_nothing_and_marks_no_effect(self):
        result = desktop_worker.close_app(
            "chrome.exe",
            windows=lambda image: [],
            post=lambda hwnd: self.fail("must not post"),
            sleep=lambda _: None,
        )
        self.assertEqual(result, {"ok": True, "windows": 0, "remaining": 0})
        self.assertIs(desktop_worker._STATE["applied"], False)

    def test_operate_maps_only_listed_keys_to_fixed_executables(self):
        seen = []
        with patch.object(desktop_worker.sys, "platform", "win32"), patch.object(
            desktop_worker, "close_app", side_effect=lambda image: seen.append(image) or {"ok": True}
        ):
            self.assertEqual(desktop_worker.operate({"action": "close_app", "app": "chrome"}), {"ok": True})
            for value in (
                {"action": "close_app", "app": "chrome.exe"},
                {"action": "close_app", "app": "chrome", "pid": 4},
                {"action": "close_app", "app": "explorador de arquivos"},
                {"action": "close_app"},
            ):
                with self.assertRaises(ValueError, msg=value):
                    desktop_worker.operate(value)
        self.assertEqual(seen, ["chrome.exe"])
