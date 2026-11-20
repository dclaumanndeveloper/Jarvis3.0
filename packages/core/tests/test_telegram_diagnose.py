"""Channel diagnosis: read-only checks, reviewed once, never sending or keeping titles/messages."""

import json
import subprocess
from unittest.mock import patch

from jarvis_core import telegram_worker
from jarvis_core.receipts import EffectState
from jarvis_core.telegram import TelegramError, run_telegram_worker
from regression_helpers import OfflineCase
from test_telegram import CHAT, TOKEN, FakeVault, TelegramCase

REPORT = {
    "bot_username": "jarvis_bot",
    "chat_reachable": True,
    "chat_kind": "supergroup",
    "bot_status": "administrator",
    "can_post": True,
    "webhook": False,
    "pending_updates": 0,
}


class ServiceTests(TelegramCase):
    def setUp(self):
        super().setUp()
        self.connect()
        original = self.bot.__call__

        def worker(value):
            if value["action"] == "diagnose":
                self.bot.calls.append(dict(value))
                if self.bot.failure is not None:
                    raise TelegramError(self.bot.failure, self.bot.reason)
                return {"ok": True, "diagnosis": dict(self.report), "chat": "…4321"}
            return original(value)

        self.report = dict(REPORT)
        self.telegram._worker = worker

    def test_the_review_says_it_only_reads_and_runs_nothing_before_confirmation(self):
        before = len(self.bot.calls)
        review = self.telegram.prepare("diagnose", {})
        self.assertIn("Nenhuma mensagem é enviada", review["preview"]["effect"])
        self.assertEqual(len(self.bot.calls), before)
        self.assertNotIn(TOKEN, json.dumps(review))

    def test_confirmed_diagnosis_is_shown_with_hints_and_kept_only_in_memory(self):
        self.assertIsNone(self.telegram.status()["diagnosis"])
        receipt = self.apply(self.telegram.prepare("diagnose", {}))
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertTrue(receipt.evidence["state_verified"])
        shown = self.telegram.status()["diagnosis"]
        self.assertEqual(shown["chat_kind"], "supergroup")
        self.assertTrue(shown["can_post"])
        self.assertIn("@jarvis_bot", shown["hints"][0])
        self.assertIn("supergrupo", " ".join(shown["hints"]))
        self.assertEqual(self.bot.calls[-1], {"workspace": str(self.root), "action": "diagnose"})
        self.assertNotIn(TOKEN, json.dumps(shown) + receipt.message)

    def test_a_blocked_chat_gets_actionable_hints(self):
        self.report.update(chat_kind="channel", bot_status="member", can_post=False, webhook=True)
        self.apply(self.telegram.prepare("diagnose", {}))
        text = " ".join(self.telegram.status()["diagnosis"]["hints"])
        self.assertIn("não pode escrever", text)
        self.assertIn("webhook", text)

    def test_an_unreachable_chat_is_reported_not_failed(self):
        self.report.update(chat_reachable=False, chat_kind=None, bot_status=None, can_post=False)
        receipt = self.apply(self.telegram.prepare("diagnose", {}))
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertIn("não foi encontrado", " ".join(self.telegram.status()["diagnosis"]["hints"]))

    def test_a_refusal_fails_without_effect_and_keeps_no_diagnosis(self):
        self.bot.failure, self.bot.reason = False, "rejected"
        receipt = self.apply(self.telegram.prepare("diagnose", {}))
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIsNone(self.telegram.status()["diagnosis"])

    def test_a_malformed_worker_answer_is_never_trusted(self):
        for broken in (
            {**REPORT, "extra": "x"},
            {**REPORT, "chat_kind": "<script>"},
            {**REPORT, "can_post": "yes"},
            {**REPORT, "pending_updates": -1},
            {**REPORT, "bot_status": "owner"},
            {**REPORT, "bot_username": "x" * 65},
            "texto",
        ):
            self.report = broken
            receipt = self.apply(self.telegram.prepare("diagnose", {}))
            self.assertEqual(receipt.state, EffectState.FAILED, broken)
            self.assertIsNone(self.telegram.status()["diagnosis"])

    def test_a_review_is_single_use(self):
        review = self.telegram.prepare("diagnose", {})
        self.assertEqual(self.apply(review).state, EffectState.CONFIRMED)
        self.assertEqual(self.apply(review).state, EffectState.FAILED)


class SilentChild:
    returncode = None

    def communicate(self, input=None, timeout=None):
        raise subprocess.TimeoutExpired("worker", timeout)

    def poll(self):
        return 0

    def wait(self, timeout=None):
        return 0


class DeadlineTests(OfflineCase):
    def test_a_silent_worker_means_nothing_was_written_for_reads_but_may_for_writes(self):
        outcomes = {}
        for action in ("diagnose", "probe", "read_messages", "send"):
            with patch("jarvis_core.telegram.subprocess.Popen", return_value=SilentChild()):
                with self.assertRaises(TelegramError) as caught:
                    run_telegram_worker({"workspace": str(self.root), "action": action})
            outcomes[action] = caught.exception.applied
        self.assertEqual(
            outcomes, {"diagnose": False, "probe": False, "read_messages": False, "send": True}
        )


class WorkerTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.vault, self.requests = FakeVault(), []
        self.addCleanup(telegram_worker._STATE.update, applied=False)
        self.answers = {
            "getMe": {"is_bot": True, "id": 77, "username": "jarvis_bot", "first_name": "Segredo"},
            "getChat": {"type": "group", "title": "TITULO PRIVADO", "id": -5},
            "getChatMember": {"status": "member", "user": {"id": 77}},
            "getWebhookInfo": {"url": "", "pending_update_count": 3},
        }
        telegram_worker.operate(
            {"workspace": str(self.root), "action": "save", "token": TOKEN, "chat_id": CHAT},
            vault=self.vault,
            http=lambda *a: {"is_bot": True},
        )

    def http(self, token, method, payload):
        self.requests.append((method, payload))
        answer = self.answers[method]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def run_diagnose(self):
        return telegram_worker.operate(
            {"workspace": str(self.root), "action": "diagnose"}, vault=self.vault, http=self.http
        )

    def test_only_read_methods_run_and_no_title_or_name_is_returned(self):
        result = self.run_diagnose()
        self.assertEqual(
            [m for m, _ in self.requests], ["getMe", "getChat", "getChatMember", "getWebhookInfo"]
        )
        self.assertEqual(self.requests[2][1], {"chat_id": CHAT, "user_id": 77})
        blob = json.dumps(result)
        for secret in ("TITULO PRIVADO", "Segredo", TOKEN, CHAT):
            self.assertNotIn(secret, blob)
        report = result["diagnosis"]
        keys = ("chat_kind", "bot_status", "can_post", "pending_updates")
        self.assertEqual(
            tuple(report[key] for key in keys),
            ("group", "member", True, 3),
        )
        self.assertFalse(report["webhook"])

    def test_channel_posting_needs_an_administrator_with_the_right(self):
        self.answers["getChat"] = {"type": "channel"}
        for member, expected in (
            ({"status": "administrator", "can_post_messages": True}, True),
            ({"status": "administrator"}, False),
            ({"status": "member"}, False),
            ({"status": "left"}, False),
        ):
            self.answers["getChatMember"] = member
            self.assertEqual(self.run_diagnose()["diagnosis"]["can_post"], expected, member)

    def test_an_unknown_chat_type_is_reported_as_other_and_never_echoed(self):
        self.answers["getChat"] = {"type": "<b>x</b>"}
        report = self.run_diagnose()["diagnosis"]
        self.assertEqual(report["chat_kind"], "other")

    def test_restricted_and_removed_members(self):
        self.answers["getChatMember"] = {"status": "restricted", "can_send_messages": False}
        self.assertFalse(self.run_diagnose()["diagnosis"]["can_post"])
        self.answers["getChatMember"] = {"status": "kicked"}
        self.assertFalse(self.run_diagnose()["diagnosis"]["can_post"])

    def test_private_chat_skips_the_membership_check(self):
        self.answers["getChat"] = {"type": "private"}
        report = self.run_diagnose()["diagnosis"]
        self.assertTrue(report["can_post"])
        self.assertNotIn("getChatMember", [m for m, _ in self.requests])

    def test_unknown_chat_is_an_answer_but_a_bad_token_is_a_refusal(self):
        self.answers["getChat"] = telegram_worker.Refused("rejected")
        report = self.run_diagnose()["diagnosis"]
        self.assertEqual((report["chat_reachable"], report["can_post"]), (False, False))
        self.answers["getMe"] = telegram_worker.Refused("rejected")
        with self.assertRaises(telegram_worker.Refused):
            self.run_diagnose()

    def test_network_failures_are_not_swallowed_and_webhook_is_reported(self):
        hook = {"url": "https://x.example/hook", "pending_update_count": "9"}
        self.answers["getWebhookInfo"] = hook
        report = self.run_diagnose()["diagnosis"]
        self.assertTrue(report["webhook"])
        self.assertIsNone(report["pending_updates"])
        self.answers["getChat"] = telegram_worker.Refused("network")
        with self.assertRaises(telegram_worker.Refused):
            self.run_diagnose()

    def test_without_a_connection_nothing_is_asked(self):
        self.vault.items.clear()
        with self.assertRaises(telegram_worker.Refused):
            self.run_diagnose()
        self.assertEqual(self.requests, [])
