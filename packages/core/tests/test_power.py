import subprocess
from pathlib import Path
from unittest.mock import patch

from jarvis_core import desktop_worker
from jarvis_core.desktop import POWER_DELAYS, SLEEP_ACTIONS, SLEEP_DELAY, DesktopError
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
            desktop_worker.power("force_shutdown", run=lambda *a, **k: self.fail("ran"))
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
                {"action": "hibernate", "delay": 0},
                {"action": "sleep"},
            ):
                with self.assertRaises(ValueError, msg=value):
                    desktop_worker.operate(value)
        self.assertEqual(seen, list(POWER_DELAYS))


class SleepReceiptTests(DesktopCase):
    def test_hibernate_and_suspend_are_only_dispatched_and_say_they_cannot_be_cancelled(self):
        for action, word in (("hibernate", "hibernar"), ("suspend", "suspender")):
            receipt = self.desktop(proposal("desktop", action, {}))
            self.assertEqual(receipt.state, EffectState.DISPATCHED, action)
            self.assertIs(receipt.evidence["state_verified"], False)
            self.assertEqual(receipt.evidence["delay_seconds"], SLEEP_DELAY)
            self.assertIn(word, receipt.message)
            self.assertIn("sem como cancelar", receipt.message)
        self.assertEqual(self.shell.calls, [{"action": "hibernate"}, {"action": "suspend"}])
        self.assertEqual(SLEEP_ACTIONS, ("hibernate", "suspend"))

    def test_a_refused_start_is_a_failure_without_effect_and_nothing_is_retried(self):
        self.shell.failure = False
        receipt = self.desktop(proposal("desktop", "hibernate", {}))
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIs(receipt.evidence["execution_skipped"], True)
        self.shell.failure = True
        self.assertEqual(self.desktop(proposal("desktop", "suspend", {})).state, EffectState.UNCERTAIN)
        self.assertEqual(len(self.shell.calls), 2)

    def test_no_parameters_are_ever_accepted(self):
        for action in SLEEP_ACTIONS:
            for parameters in ({"delay": 0}, {"force": True}, {"seconds": 5}):
                self.assertEqual(self.desktop(proposal("desktop", action, parameters)).state, EffectState.FAILED)
        self.assertEqual(self.shell.calls, [])


class SleepConversationTests(DesktopCase):
    def test_review_says_there_is_no_cancel_and_nothing_runs_before_confirmation(self):
        for text, action in (
            ("hibernar o computador", "hibernate"),
            ("Jarvis, hiberne o PC.", "hibernate"),
            ("suspender o notebook", "suspend"),
            ("suspenda o computador", "suspend"),
        ):
            self.assertTrue(self.commands.recognizes(text), text)
            outcome = self.commands.prepare(text)
            self.assertEqual(outcome["routing"], "proposal", (text, outcome))
            self.assertEqual(outcome["review"]["action"], action, text)
            data = outcome["review"]["data"]
            self.assertEqual(data["delay_seconds"], SLEEP_DELAY)
            self.assertIn("sem como cancelar", data["effect"])
            self.assertIn("salve o trabalho", data["effect"])
        self.assertIn("hibernação estiver ativada", self.commands.prepare("hibernar o computador")["review"]["data"]["effect"])
        self.assertEqual(self.shell.calls, [])

    def test_confirmation_runs_once(self):
        outcome = self.commands.prepare("suspender o computador")
        self.assertEqual(self.apply(outcome).state, EffectState.DISPATCHED)
        self.assertEqual(self.shell.calls, [{"action": "suspend"}])
        self.assertEqual(self.apply(outcome).state, EffectState.FAILED)

    def test_questions_and_look_alikes_are_not_commands(self):
        for text in (
            "como hibernar o computador?", "hibernar", "suspender", "suspender o processo", "suspender a assinatura",
            "hibernar o servidor da empresa", "suspender o computador do João",
        ):
            self.assertFalse(self.commands.recognizes(text), text)
        for text in ("não suspenda o computador", "não hiberne o notebook"):
            self.assertEqual(self.commands.prepare(text)["routing"], "query", text)
        self.assertEqual(self.commands._pending, {})
        self.assertEqual(self.shell.calls, [])


class SleepWorkerTests(DesktopCase):
    def setUp(self):
        super().setUp()
        desktop_worker._STATE["applied"] = False
        self.root_dir = self.root / "windows"
        (self.root_dir / "System32").mkdir(parents=True)
        (self.root_dir / "System32" / "shutdown.exe").write_bytes(b"")
        self.calls = []

    def popen(self, command, **kwargs):
        self.calls.append((command, kwargs))
        return object()

    def test_hibernate_starts_a_detached_helper_with_fixed_code_and_no_shell(self):
        result = desktop_worker.sleep_system("hibernate", popen=self.popen, system_root=self.root_dir, python="py")
        self.assertEqual(result, {"ok": True})
        (command, kwargs), = self.calls
        tool = str(self.root_dir / "System32" / "shutdown.exe")
        self.assertEqual(command[0], "py")
        self.assertEqual(command[1], "-c")
        self.assertEqual(command[3:], [tool, str(SLEEP_DELAY)])
        self.assertIn("'/h'", command[2])
        self.assertIs(kwargs["shell"], False)
        self.assertTrue(kwargs["creationflags"] & 0x00000008, "DETACHED_PROCESS")
        self.assertTrue(kwargs["creationflags"] & 0x01000000, "tries to leave the job object")
        self.assertIs(desktop_worker._STATE["applied"], True)

    def test_suspend_uses_the_windows_api_not_rundll32(self):
        desktop_worker.sleep_system("suspend", popen=self.popen, python="py")
        (command, _), = self.calls
        self.assertEqual(command[3:], [str(SLEEP_DELAY)])
        self.assertIn("SetSuspendState(False, False, False)", command[2])
        self.assertNotIn("rundll32", command[2])

    def test_when_breakaway_is_forbidden_it_starts_again_without_it_and_a_second_refusal_means_nothing_scheduled(self):
        flags = []

        def popen(command, **kwargs):
            flags.append(kwargs["creationflags"])
            if kwargs["creationflags"] & 0x01000000:
                raise OSError("access denied")
            return object()

        desktop_worker.sleep_system("suspend", popen=popen, python="py")
        self.assertEqual(len(flags), 2)
        self.assertFalse(flags[1] & 0x01000000)

        def refuse(command, **kwargs):
            raise OSError("no")

        with self.assertRaises(OSError):
            desktop_worker.sleep_system("suspend", popen=refuse, python="py")
        self.assertIs(desktop_worker._STATE["applied"], False)

    def test_unknown_actions_and_a_missing_tool_are_refused_before_starting(self):
        with self.assertRaises(ValueError):
            desktop_worker.sleep_system("sleep", popen=lambda *a, **k: self.fail("ran"))
        (self.root_dir / "System32" / "shutdown.exe").unlink()
        with self.assertRaises(OSError):
            desktop_worker.sleep_system("hibernate", popen=lambda *a, **k: self.fail("ran"), system_root=self.root_dir)

    def test_operate_accepts_only_exact_parameterless_requests(self):
        seen = []
        with patch.object(desktop_worker.sys, "platform", "win32"), patch.object(
            desktop_worker, "sleep_system", side_effect=lambda action: seen.append(action) or {"ok": True}
        ):
            for action in SLEEP_ACTIONS:
                self.assertEqual(desktop_worker.operate({"action": action}), {"ok": True})
            for value in ({"action": "hibernate", "delay": 0}, {"action": "sleep"}, {"action": "Hibernate"}):
                with self.assertRaises(ValueError, msg=value):
                    desktop_worker.operate(value)
        self.assertEqual(seen, list(SLEEP_ACTIONS))
