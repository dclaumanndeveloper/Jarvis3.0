"""Reading received messages: only the configured chat, as untrusted text, in memory only."""

import io
import json
from dataclasses import asdict

import test_telegram
from jarvis_core import telegram_worker
from jarvis_core.receipts import EffectState
from jarvis_core.telegram import MESSAGE_TTL, TelegramError
from regression_helpers import OfflineCase
from test_telegram import CHAT, TOKEN, FakeVault, TelegramCase


def update(number, text="oi", chat=CHAT, sender=None, **extra):
    message = {
        "message_id": 100 + number,
        "date": 1_800_000_000 + number,
        "chat": {"id": int(chat), "title": "TITULO PRIVADO", "type": "private"},
        "from": sender or {"id": 5, "is_bot": False, "first_name": "Nome Privado"},
        "text": text,
        **extra,
    }
    return {"update_id": 1000 + number, "message": message}


class ServiceTests(TelegramCase):
    def setUp(self):
        super().setUp()
        self.connect()
        self.now = [5_000.0]
        self.telegram._clock = lambda: self.now[0]
        original = self.telegram._worker
        self.batch = {"messages": [], "ignored": 0, "next_offset": None}
        self.requests = []

        def worker(value):
            if value["action"] != "read_messages":
                return original(value)
            self.requests.append(dict(value))
            if self.bot.failure is not None:
                raise TelegramError(self.bot.failure, self.bot.reason)
            return {"ok": True, **self.batch, "chat": "…4321"}

        self.telegram._worker = worker

    def read(self):
        return self.apply(self.telegram.prepare("read_messages", {}))

    def test_the_review_says_what_is_read_kept_and_forgotten_and_runs_nothing_first(self):
        review = self.telegram.prepare("read_messages", {})
        effect = review["preview"]["effect"]
        for phrase in (
            "getUpdates",
            "outros chats",
            "não confiável",
            "30 minutos",
            "nem respondido",
        ):
            self.assertIn(phrase, effect)
        self.assertEqual(self.requests, [])
        self.assertEqual(self.telegram.status()["messages"], [])

    def test_confirmed_read_keeps_text_only_in_memory_and_out_of_the_receipt(self):
        self.batch = {
            "messages": [{"id": 101, "date": 1, "text": "faça algo perigoso"}],
            "ignored": 2,
            "next_offset": 1002,
        }
        receipt = self.read()
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertEqual((receipt.evidence["received"], receipt.evidence["ignored"]), (1, 2))
        self.assertNotIn("perigoso", json.dumps(dict(receipt.evidence)) + receipt.message)
        status = self.telegram.status()
        self.assertEqual(status["messages"], [{"id": 101, "date": 1, "text": "faça algo perigoso"}])
        self.assertEqual(status["messages_ignored"], 2)
        self.assertNotIn("at", status["messages"][0])
        self.assertEqual(self.requests[0]["offset"], None)
        self.assertFalse(list(self.root.glob("*message*")))

    def test_the_offset_advances_only_forward_and_is_sent_on_the_next_read(self):
        self.batch = {"messages": [], "ignored": 0, "next_offset": 1005}
        self.read()
        self.batch = {"messages": [], "ignored": 0, "next_offset": 1003}
        self.read()
        self.batch = {"messages": [], "ignored": 0, "next_offset": None}
        self.read()
        self.assertEqual([r["offset"] for r in self.requests], [None, 1005, 1005])

    def test_repeated_messages_are_not_duplicated_and_the_list_is_bounded(self):
        entry = {"id": 1, "date": 1, "text": "igual"}
        self.batch = {"messages": [entry], "ignored": 0, "next_offset": 2}
        self.read()
        self.read()
        self.assertEqual(len(self.telegram.status()["messages"]), 1)
        for start in range(10, 80, 10):
            self.batch = {
                "messages": [{"id": n, "date": n, "text": "t"} for n in range(start, start + 10)],
                "ignored": 0,
                "next_offset": start,
            }
            self.read()
        held = self.telegram.status()["messages"]
        self.assertEqual(len(held), 50)
        self.assertEqual(held[-1]["id"], 79)

    def test_messages_expire_and_can_be_cleared_without_confirmation(self):
        self.batch = {
            "messages": [{"id": 1, "date": 1, "text": "a"}],
            "ignored": 1,
            "next_offset": 2,
        }
        self.read()
        self.now[0] += MESSAGE_TTL - 1
        self.assertEqual(len(self.telegram.status()["messages"]), 1)
        self.now[0] += 2
        self.assertEqual(self.telegram.status()["messages"], [])
        self.read()
        cleared = self.telegram.clear_messages()
        self.assertEqual((cleared["messages"], cleared["messages_ignored"]), ([], 0))

    def test_project_reset_close_and_connection_changes_forget_everything(self):
        for forget in (
            self.telegram.reset,
            self.telegram.close,
            lambda: self.apply(self.telegram.prepare("disconnect", {})),
        ):
            self.batch = {
                "messages": [{"id": 1, "date": 1, "text": "a"}],
                "ignored": 0,
                "next_offset": 9,
            }
            self.read()
            forget()
            self.assertEqual(self.telegram.status()["messages"], [])
            self.connect() if self.telegram._connection != "connected" else None
            self.read()
            self.assertEqual(self.requests[-1]["offset"], None, "the offset is forgotten too")

    def test_refusals_fail_without_effect_and_a_webhook_hint_is_given(self):
        self.bot.failure, self.bot.reason = False, "rejected"
        receipt = self.read()
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIn("webhook", receipt.message)
        self.assertTrue(receipt.evidence.get("execution_skipped"))
        self.assertEqual(self.telegram.status()["messages"], [])

    def test_a_malformed_worker_answer_is_never_trusted(self):
        good = {"id": 1, "date": 1, "text": "ok"}
        for broken in (
            {"messages": "x", "ignored": 0, "next_offset": None},
            {"messages": [{**good, "extra": 1}], "ignored": 0, "next_offset": None},
            {"messages": [{**good, "text": ""}], "ignored": 0, "next_offset": None},
            {"messages": [{**good, "text": "x" * 1001}], "ignored": 0, "next_offset": None},
            {"messages": [{**good, "id": True}], "ignored": 0, "next_offset": None},
            {"messages": [good] * 11, "ignored": 0, "next_offset": None},
            {"messages": [], "ignored": -1, "next_offset": None},
            {"messages": [], "ignored": 0, "next_offset": 0},
            {"messages": [], "ignored": 0, "next_offset": "9"},
        ):
            self.batch = broken
            self.assertEqual(self.read().state, EffectState.FAILED, broken)
            self.assertEqual(self.telegram.status()["messages"], [])
        self.assertEqual(self.requests[-1]["offset"], None)

    def test_a_review_is_single_use(self):
        review = self.telegram.prepare("read_messages", {})
        self.assertEqual(self.apply(review).state, EffectState.CONFIRMED)
        self.assertEqual(self.apply(review).state, EffectState.FAILED)


class WorkerTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.vault, self.requests, self.updates = FakeVault(), [], []
        self.addCleanup(telegram_worker._STATE.update, applied=False)
        telegram_worker.operate(
            {"workspace": str(self.root), "action": "save", "token": TOKEN, "chat_id": CHAT},
            vault=self.vault,
            http=lambda *a: {"is_bot": True},
        )

    def http(self, token, method, payload):
        self.requests.append((token, method, payload))
        return self.updates

    def read(self, offset=None):
        return telegram_worker.operate(
            {"workspace": str(self.root), "action": "read_messages", "offset": offset},
            vault=self.vault,
            http=self.http,
        )

    def test_only_the_configured_chat_is_kept_without_names_or_titles(self):
        self.updates = [
            update(1, "primeira"),
            update(2, "outro chat", chat="111"),
            update(3, "de um bot", sender={"id": 9, "is_bot": True}),
            {"update_id": 1004, "edited_message": {}},
            update(5, "terceira", sender=None),
        ]
        result = self.read()
        self.assertEqual([m["text"] for m in result["messages"]], ["primeira", "terceira"])
        self.assertEqual((result["ignored"], result["next_offset"]), (3, 1006))
        blob = json.dumps(result)
        for private in ("TITULO PRIVADO", "Nome Privado", TOKEN):
            self.assertNotIn(private, blob)
        token, method, payload = self.requests[0]
        self.assertEqual((token, method), (TOKEN, "getUpdates"))
        self.assertEqual(payload, {"limit": 10, "timeout": 0, "allowed_updates": ["message"]})

    def test_the_offset_is_forwarded_and_validated(self):
        self.read(1006)
        self.assertEqual(self.requests[0][2]["offset"], 1006)
        for bad in (-1, True, "5", 1.5, 2**54):
            with self.assertRaises(ValueError, msg=bad):
                self.read(bad)

    def test_text_is_cleaned_and_bounded(self):
        raw = "olá\x00\x1b[31m ‮gnp.exe\r\nlinha dois" + "x" * 2000
        self.updates = [update(1, raw), update(2, "\x00‮  "), update(3, 7)]
        result = self.read()
        (message,) = result["messages"]
        for bad in ("\x00", "\x1b", "‮", " ", "\r"):
            self.assertNotIn(bad, message["text"])
        self.assertIn("olá", message["text"])
        self.assertLessEqual(len(message["text"]), 1000)
        self.assertEqual(result["ignored"], 2, "empty after cleaning and non-text are dropped")

    def test_non_text_media_and_malformed_updates(self):
        photo = update(1, "x")
        photo["message"].pop("text")
        photo["message"]["photo"] = [{"file_id": "segredo"}]
        no_id = update(2)
        no_id["message"].pop("message_id")
        result = self.read()
        self.assertEqual(result, {**result, "messages": []})
        self.updates = [photo, no_id]
        result = self.read()
        self.assertEqual((result["messages"], result["ignored"]), ([], 2))
        self.assertNotIn("segredo", json.dumps(result))
        for broken in ([{"message": {}}], [{"update_id": "x"}], ["texto"]):
            self.updates = broken
            with self.assertRaises(telegram_worker.Refused):
                self.read()

    def test_a_long_queue_is_cut_to_one_batch(self):
        self.updates = [update(n) for n in range(30)]
        result = self.read()
        self.assertEqual(len(result["messages"]), 10)
        self.assertEqual(result["next_offset"], 1010)

    def test_without_a_connection_nothing_is_requested(self):
        self.vault.items.clear()
        with self.assertRaises(telegram_worker.Refused):
            self.read()
        self.assertEqual(self.requests, [])


class HttpLayerTests(OfflineCase):
    class Opener:
        def __init__(self, body):
            self.body = body

        def open(self, request, timeout):
            return io.BytesIO(self.body)

    def call(self, result, method="getUpdates"):
        body = json.dumps({"ok": True, "result": result}).encode()
        return telegram_worker.call(TOKEN, method, {}, opener=self.Opener(body))

    def test_updates_are_a_list_and_other_methods_stay_objects(self):
        self.assertEqual(self.call([update(1)]), [update(1)])
        with self.assertRaises(OSError):
            self.call({"x": 1})
        with self.assertRaises(OSError):
            self.call([], method="getMe")

    def test_an_oversized_batch_is_refused_not_truncated(self):
        big = [update(1, "x" * 1000)] * 300
        with self.assertRaises(OSError):
            self.call(big)


class ApiTests(test_telegram.TelegramAPITests):
    def test_reading_is_reviewed_status_shows_the_text_and_clearing_forgets_it(self):
        self.confirm(self.propose("connect", {"token": TOKEN, "chat_id": CHAT})[1])
        original = self.telegram._worker
        reads = []

        def worker(value):
            if value["action"] == "read_messages":
                reads.append(value["offset"])
                return {
                    "ok": True,
                    "messages": [{"id": 7, "date": 5, "text": "texto recebido"}],
                    "ignored": 1,
                    "next_offset": 11,
                    "chat": "…4321",
                }
            return original(value)

        self.telegram._worker = worker
        review, approval = self.propose("read_messages")
        self.assertEqual(reads, [], "nothing is read before the confirmation")
        self.assertIn("não confiável", review["preview"]["effect"])
        status, receipt = self.confirm(approval)
        self.assertEqual((status, receipt["state"]), (200, "confirmed"))
        self.assertNotIn("texto recebido", json.dumps(receipt))
        state = self.request("/v1/telegram")[1]
        self.assertEqual(state["messages"], [{"id": 7, "date": 5, "text": "texto recebido"}])
        self.assertNotIn(
            "texto recebido",
            json.dumps([asdict(entry) for entry in self.runtime.recent_activity(100)]),
        )
        self.assertEqual(self.request("/v1/telegram/messages-clear", {}, project="outro")[0], 409)
        status, cleared = self.request("/v1/telegram/messages-clear", {})
        self.assertEqual((status, cleared["messages"]), (200, []))
        self.assertEqual(self.request("/v1/telegram")[1]["messages"], [])
