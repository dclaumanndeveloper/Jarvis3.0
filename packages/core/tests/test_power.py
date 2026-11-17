import subprocess
from pathlib import Path
from unittest.mock import patch

from jarvis_core import desktop_worker
from jarvis_core.desktop import POWER_DELAYS, DesktopError
from jarvis_core.receipts import EffectState
from regression_helpers import proposal
from test_desktop import DesktopCase, FakeShell


class PowerReceiptTests(DesktopCase):
    def test_shutdown_and_restart_are_only_dispatched_with_the_delay_and_cancel_hint(self):
        for action, word in (("shutdown", "desligar"), ("restart", "reiniciar")):
            receipt = self.desktop(proposal("desktop", action, {}))
            self.assertEqual(receipt.state, EffectState.DISPATCHED, action)
            self.assertIs(receipt.evidence["state_verified"], False)
            self.assertEqual(receipt.evidence["delay_seconds"], 60)
            self.assertIn(word, receipt.message)
            self.assertIn("cancelar desligamento", receipt.message)
        self.assertEqual(
            self.shell.calls, [{"action": "shutdown"}, {"action": "restart"}]
        )

    def test_cancel_is_confirmed_by_the_windows_exit_code(self):
        receipt = self.desktop(proposal("desktop", "cancel_shutdown", {}))
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertIs(receipt.evidence["state_verified"], True)

    def test_refusal_is_a_failure_without_effect_and_interruption_is_uncertain(self):
        self.shell.failure = False
        receipt = self.desktop(proposal("desktop", "shutdown", {}))
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIs(receipt.evidence["execution_skipped"], True)
        self.shell.failure = True
        self.assertEqual(
            self.desktop(proposal("desktop", "restart", {})).state, EffectState.UNCERTAIN
        )
        self.assertEqual(len(self.shell.calls), 2)  # never retried

    def test_no_parameters_are_ever_accepted(self):
        for action in POWER_DELAYS:
            for parameters in ({"delay": 0}, {"force": True}, {"seconds": 5}):
                receipt = self.desktop(proposal("desktop", action, parameters))
                self.assertEqual(receipt.state, EffectState.FAILED, (action, parameters))
        self.assertEqual(self.shell.calls, [])
        self.assertEqual(POWER_DELAYS, {"shutdown": 60, "restart": 60, "cancel_shutdown": 0})


class PowerConversationTests(DesktopCase):
    def test_review_names_the_delay_and_the_loss_risk_before_any_effect(self):
        for text, action in (
            ("desligar o computador", "shutdown"),
            ("Jarvis, desligue o PC.", "shutdown"),
            ("reiniciar o computador", "restart"),
            ("reinicie o notebook", "restart"),
            ("cancelar desligamento", "cancel_shutdown"),
            ("cancele o reinício do computador", "cancel_shutdown"),
        ):
            self.assertTrue(self.commands.recognizes(text), text)
            outcome = self.commands.prepare(text)
            self.assertEqual(outcome["routing"], "proposal", (text, outcome))
            self.assertEqual(outcome["review"]["action"], action, text)
        self.assertEqual(self.shell.calls, [])
        shutdown = self.commands.prepare("desligar o computador")["review"]["data"]
        self.assertEqual(shutdown["delay_seconds"], 60)
        self.assertIn("trabalho não salvo pode ser perdido", shutdown["effect"])
        self.assertIn("cancelar desligamento", shutdown["effect"])

    def test_confirmation_runs_once_and_texts_never_confirm(self):
        outcome = self.commands.prepare("reiniciar o computador")
        self.assertIn("não confirma", outcome["message"])
        self.assertEqual(self.commands.prepare("sim")["routing"], "query")
        self.assertEqual(self.shell.calls, [])
        self.assertEqual(self.apply(outcome).state, EffectState.DISPATCHED)
        self.assertEqual(self.shell.calls, [{"action": "restart"}])
        self.assertEqual(self.apply(outcome).state, EffectState.FAILED)
        self.assertEqual(self.commands.prepare("desfazer")["routing"], "query")

    def test_questions_and_look_alikes_are_not_commands(self):
        for text in (
            "como desligar o computador?",
            "desligar o som",
            "desligar o computador do João",
            "desligar",
            "reiniciar o roteador",
            "cancelar desligamento do servidor da empresa",
            "agende todo dia às 22:00 desligar o computador",
        ):
            outcome = self.commands.prepare(text)
            self.assertNotEqual(
                outcome.get("review", {}).get("action"), "shutdown", text
            )
        self.assertFalse(self.commands.recognizes("como desligar o computador?"))
        self.assertEqual(self.commands.prepare("não desligue o computador")["routing"], "query")
        self.assertEqual(self.commands._pending, {})


class PowerWorkerTests(DesktopCase):
    def setUp(self):
        super().setUp()
        desktop_worker._STATE["applied"] = False
        self.root_dir = self.root / "windows"
        (self.root_dir / "System32").mkdir(parents=True)
        (self.root_dir / "System32" / "shutdown.exe").write_bytes(b"")

    def run_power(self, action, code=0, error=None):
        calls = []

        def run(command, **kwargs):
            calls.append((command, kwargs))
            if error:
                raise error
            return subprocess.CompletedProcess(command, code)

        try:
            return desktop_worker.power(action, run=run, system_root=self.root_dir), calls
        finally:
            self.calls = calls

    def test_fixed_tool_flags_and_delay_without_shell_or_request_text(self):
        tool = str(self.root_dir / "System32" / "shutdown.exe")
        for action, expected in (
            ("shutdown", [tool, "/s", "/t", "60"]),
            ("restart", [tool, "/r", "/t", "60"]),
            ("cancel_shutdown", [tool, "/a"]),
        ):
            result, calls = self.run_power(action)
            self.assertEqual(result, {"ok": True})
            self.assertEqual(calls[0][0], expected)
            self.assertIs(calls[0][1]["shell"], False)
            self.assertEqual(calls[0][1]["timeout"], 10)

    def test_non_zero_exit_means_nothing_changed_and_timeout_may_have_scheduled(self):
        with self.assertRaises(OSError):
            self.run_power("shutdown", code=1190)
        self.assertIs(desktop_worker._STATE["applied"], False)
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_power("shutdown", error=subprocess.TimeoutExpired("shutdown", 10))
        self.assertIs(desktop_worker._STATE["applied"], True)

    def test_unknown_actions_and_missing_tool_are_refused_before_running(self):
        with self.assertRaises(ValueError):
            desktop_worker.power("hibernate", run=lambda *a, **k: self.fail("ran"))
        (self.root_dir / "System32" / "shutdown.exe").unlink()
        with self.assertRaises(OSError):
            desktop_worker.power("shutdown", run=lambda *a, **k: self.fail("ran"), system_root=self.root_dir)

    def test_operate_accepts_only_exact_parameterless_requests(self):
        seen = []
        with patch.object(desktop_worker.sys, "platform", "win32"), patch.object(
            desktop_worker, "power", side_effect=lambda action: seen.append(action) or {"ok": True}
        ):
            for action in POWER_DELAYS:
                self.assertEqual(desktop_worker.operate({"action": action}), {"ok": True})
            for value in (
                {"action": "shutdown", "delay": 0},
                {"action": "force_shutdown"},
                {"action": "hibernate"},
            ):
                with self.assertRaises(ValueError, msg=value):
                    desktop_worker.operate(value)
        self.assertEqual(seen, list(POWER_DELAYS))
