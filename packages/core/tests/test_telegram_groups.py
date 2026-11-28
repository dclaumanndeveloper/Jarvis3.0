"""Phase 15.7: Telegram groups by a name you choose, and batches where every message is reviewed."""

import json

from jarvis_core import telegram_worker
from jarvis_core.receipts import EffectState
from jarvis_core.telegram_groups import TelegramGroups
from test_telegram import CHAT, TOKEN, FakeVault, TelegramCase

GROUP = "-1001234567890"


class GroupBot:
    """Adds ``send_to`` to the synthetic worker."""

    def __init__(self, bot):
        self.bot = bot

    def __call__(self, value):
        if value["action"] == "send_to":
            self.bot.calls.append(dict(value))
            return {"ok": True, "message_id": 77, "chat": "…7890"}
        return self.bot(value)


class GroupTests(TelegramCase):
    def setUp(self):
        super().setUp()
        self.telegram._worker = GroupBot(self.bot)
        self.connect()

    def add(self, label="Família", chat=GROUP):
        review = self.telegram.prepare("add_group", {"label": label, "chat_id": chat})
        self.assertEqual(self.bot.calls[-1]["action"], "save", "adding sends nothing")
        receipt = self.apply(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        return review

    def test_adding_a_group_is_reviewed_local_and_kept_outside_secrets(self):
        self.assertEqual(self.telegram.status()["groups"], [])
        review = self.add()
        self.assertIn("Nada é enviado agora", review["preview"]["effect"])
        self.assertEqual(self.telegram.status()["groups"], [{"label": "Família", "chat": "…7890"}])
        stored = json.loads((self.root / "telegram-groups.json").read_text(encoding="utf-8"))
        self.assertEqual(stored, {"version": 1, "groups": [{"label": "Família", "chat_id": GROUP}]})
        self.assertNotIn(TOKEN, json.dumps(stored))
        for label, chat in (("família", "-1009"), ("Outro", GROUP), ("x", "123456"), ("", GROUP)):
            with self.subTest(label=label, chat=chat), self.assertRaises(ValueError):
                self.telegram.prepare("add_group", {"label": label, "chat_id": chat})

    def test_a_group_message_is_reviewed_with_a_strong_warning_and_sent_only_there(self):
        self.add()
        review = self.telegram.prepare("send_group", {"group": "família", "text": "Chego às 19h"})
        self.assertIn("VAI PARA UM GRUPO", review["preview"]["effect"])
        self.assertEqual(review["preview"]["group"], "Família")
        self.assertNotIn(GROUP, json.dumps(review), "the full chat id stays in the core")
        self.assertIn("GRUPO", self.telegram.summary(review))
        receipt = self.apply(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertEqual(
            self.bot.calls[-1],
            {
                "workspace": str(self.root),
                "action": "send_to",
                "chat_id": GROUP,
                "text": "Chego às 19h",
            },
        )
        self.assertEqual(
            self.telegram.status()["chat"], "…4321", "the configured chat is unchanged"
        )
        with self.assertRaisesRegex(ValueError, "não encontrado"):
            self.telegram.prepare("send_group", {"group": "Trabalho", "text": "x"})

    def test_a_batch_makes_one_review_per_message_and_is_all_or_nothing(self):
        self.add()
        batch = self.telegram.prepare_batch(
            [
                {"group": "Família", "text": "um"},
                {"group": "", "text": "dois"},
                {"group": "Família", "text": "três"},
            ]
        )["batch"]
        self.assertEqual(
            [item["preview"]["batch"] for item in batch], ["1 de 3", "2 de 3", "3 de 3"]
        )
        self.assertEqual(len({item["request_id"] for item in batch}), 3)
        sent_before = len([c for c in self.bot.calls if c["action"] in {"send", "send_to"}])
        self.assertEqual(sent_before, 0, "preparing sends nothing")
        self.assertEqual(self.apply(batch[1]).state, EffectState.CONFIRMED)
        self.assertEqual(self.bot.calls[-1]["action"], "send")
        self.assertEqual(self.bot.calls[-1]["text"], "dois")
        self.telegram.discard()
        with self.assertRaisesRegex(ValueError, "Mensagem 2"):
            self.telegram.prepare_batch([{"text": "ok"}, {"group": "Nenhum", "text": "x"}])
        self.assertEqual(self.telegram.status()["pending"], 0, "a failed batch leaves nothing open")
        with self.assertRaises(ValueError):
            self.telegram.prepare_batch([{"text": str(n)} for n in range(6)])
        self.telegram.prepare("send_test", {})
        with self.assertRaisesRegex(ValueError, "cinco revisões"):
            self.telegram.prepare_batch([{"text": str(n)} for n in range(5)])

    def test_removing_a_group_needs_no_confirmation_and_drops_its_reviews(self):
        self.add()
        review = self.telegram.prepare("send_group", {"group": "Família", "text": "x"})
        self.telegram.remove_group("família")
        self.assertEqual(self.telegram.status()["groups"], [])
        self.assertEqual(self.apply(review).state, EffectState.FAILED)
        with self.assertRaises(ValueError):
            self.telegram.remove_group("Família")

    def test_a_corrupt_list_is_preserved_and_blocks_group_sends(self):
        (self.root / "telegram-groups.json").write_text('{"version": 2}', encoding="utf-8")
        status = self.telegram.status()
        self.assertEqual(status["groups"], [])
        self.assertIn("preservado", status["groups_error"])
        with self.assertRaises(ValueError):
            self.telegram.prepare("send_group", {"group": "Família", "text": "x"})
        self.assertEqual(
            (self.root / "telegram-groups.json").read_text(encoding="utf-8"), '{"version": 2}'
        )


class WorkerTests(TelegramCase):
    def test_the_worker_sends_only_to_a_listed_group(self):
        vault = FakeVault()
        name = telegram_worker.service(str(self.root))
        vault.set_password(name, "bot", json.dumps({"token": TOKEN, "chat_id": CHAT}))
        sent = []

        def http(token, method, payload):
            sent.append((method, payload))
            return {"message_id": 5}

        value = {"workspace": str(self.root), "action": "send_to", "chat_id": GROUP, "text": "oi"}
        with self.assertRaises(ValueError):
            telegram_worker.operate(value, vault=vault, http=http)
        self.assertEqual(sent, [])
        TelegramGroups(self.root).add("Família", GROUP)
        result = telegram_worker.operate(value, vault=vault, http=http)
        self.assertEqual(result["chat"], "…7890")
        self.assertEqual(
            sent,
            [("sendMessage", {"chat_id": GROUP, "text": "oi", "disable_web_page_preview": True})],
        )


class RuleItemTests(TelegramCase):
    def test_messages_already_read_become_rule_inputs_only(self):
        self.assertEqual(self.telegram.rule_items(), [])
        self.telegram._messages = [
            {"id": 9, "date": 0, "text": "reunião às 15h", "at": self.telegram._clock()}
        ]
        self.assertEqual(
            self.telegram.rule_items(),
            [
                {
                    "id": "telegram:9",
                    "kind": "telegram_message",
                    "title": "Mensagem do Telegram",
                    "body": "reunião às 15h",
                }
            ],
        )
