"""Phase 16.3: undo a Telegram send by deleting the bot's own message, reviewed, within 48 h."""

import json

from jarvis_core import telegram_worker
from jarvis_core.receipts import EffectState
from jarvis_core.telegram_groups import TelegramGroups
from test_telegram import CHAT, TOKEN, FakeVault, TelegramCase
from test_telegram_groups import GROUP, GroupBot


class DeletingBot(GroupBot):
    def __call__(self, value):
        if value["action"] == "delete":
            self.bot.calls.append(dict(value))
            return {"ok": True, "deleted": True}
        return super().__call__(value)


class UndoTests(TelegramCase):
    def setUp(self):
        super().setUp()
        self.now = [1000.0]
        self.telegram._clock = lambda: self.now[0]
        self.telegram._worker = DeletingBot(self.bot)
        self.connect()

    def send(self, action="send_text", **payload):
        review = self.telegram.prepare(action, {"text": "Chego às 19h", **payload})
        self.assertEqual(self.apply(review).state, EffectState.CONFIRMED)
        return self.telegram.status()["sent"][0]

    def test_a_sent_message_can_be_deleted_after_its_own_review(self):
        sent = self.send()
        self.assertEqual(
            (sent["label"], sent["preview"], sent["can_delete"]),
            ("chat configurado", "Chego às 19h", True),
        )
        review = self.telegram.prepare("delete_sent", {"key": sent["key"]})
        self.assertIn("APAGA PARA TODOS", review["preview"]["effect"])
        self.assertFalse(
            any(call["action"] == "delete" for call in self.bot.calls), "reviewing deletes nothing"
        )
        self.assertIn("APAGAR PARA TODOS", self.telegram.summary(review))
        receipt = self.apply(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        self.assertEqual(
            self.bot.calls[-1],
            {"workspace": str(self.root), "action": "delete", "message_id": 42, "chat_id": None},
        )
        self.assertEqual(self.telegram.status()["sent"], [])

    def test_a_group_message_is_deleted_in_that_group_and_old_ones_are_refused(self):
        TelegramGroups(self.root).add("Família", GROUP)
        sent = self.send("send_group", group="Família")
        self.assertEqual(sent["label"], "grupo “Família”")
        self.apply(self.telegram.prepare("delete_sent", {"key": sent["key"]}))
        self.assertEqual(self.bot.calls[-1]["chat_id"], GROUP)
        sent = self.send()
        self.now[0] += 48 * 3600
        self.assertFalse(self.telegram.status()["sent"][0]["can_delete"])
        with self.assertRaisesRegex(ValueError, "48 horas"):
            self.telegram.prepare("delete_sent", {"key": sent["key"]})
        with self.assertRaisesRegex(ValueError, "não encontrada"):
            self.telegram.prepare("delete_sent", {"key": "nada"})

    def test_disconnecting_forgets_what_could_be_undone(self):
        self.send()
        self.apply(self.telegram.prepare("disconnect", {}))
        self.assertEqual(self.telegram.status()["sent"], [])


class WorkerTests(TelegramCase):
    def test_the_worker_deletes_only_in_the_configured_chat_or_a_listed_group(self):
        vault = FakeVault()
        vault.set_password(
            telegram_worker.service(str(self.root)),
            "bot",
            json.dumps({"token": TOKEN, "chat_id": CHAT}),
        )
        calls = []

        def http(token, method, payload):
            calls.append((method, payload))
            return {"deleted": True}

        base = {"workspace": str(self.root), "action": "delete", "message_id": 5}
        self.assertTrue(
            telegram_worker.operate({**base, "chat_id": None}, vault=vault, http=http)["deleted"]
        )
        self.assertEqual(calls, [("deleteMessage", {"chat_id": CHAT, "message_id": 5})])
        for bad in (
            {**base, "chat_id": GROUP},
            {**base, "chat_id": None, "message_id": 0},
            {**base, "chat_id": None, "message_id": True},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                telegram_worker.operate(bad, vault=vault, http=http)
        self.assertEqual(len(calls), 1)
