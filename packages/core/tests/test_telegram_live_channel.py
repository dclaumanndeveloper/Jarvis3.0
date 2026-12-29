"""Pareamento, chat privado, encaminhamento e polling do canal Telegram."""

from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from jarvis_core.telegram_channel import TelegramConversationChannel
from jarvis_core.telegram_poll import TelegramConversationPoller
from jarvis_core.telegram_worker import poll_conversation_updates


class TelegramLiveChannelTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.workspace = Path(self._tmp.name).resolve()
        self.sent: list[tuple[str, str]] = []
        self.channel = TelegramConversationChannel(
            self.workspace, send_fn=lambda cid, txt: self.sent.append((cid, txt))
        )

    def test_pairing_accepts_private_code_and_ignores_others(self) -> None:
        started = self.channel.start_pairing()
        code = started["pairing_code"]
        self.channel.set_polling(True)
        stranger = self.channel.handle_inbound(
            {"chat_id": "111", "sender_id": "111", "chat_type": "private", "text": "oi"}
        )
        self.assertTrue(stranger["ignored"])
        group = self.channel.handle_inbound(
            {
                "chat_id": "-100",
                "sender_id": "222",
                "chat_type": "group",
                "text": code,
            }
        )
        self.assertTrue(group["ignored"])
        forwarded = self.channel.handle_inbound(
            {
                "chat_id": "333",
                "sender_id": "333",
                "chat_type": "private",
                "forwarded": True,
                "text": code,
            }
        )
        self.assertTrue(forwarded["ignored"])
        paired = self.channel.handle_inbound(
            {"chat_id": "444555", "sender_id": "444555", "chat_type": "private", "text": code}
        )
        self.assertTrue(paired["paired"])
        self.assertTrue(self.channel.status()["paired"])
        reply = self.channel.handle_inbound(
            {
                "chat_id": "444555",
                "sender_id": "444555",
                "chat_type": "private",
                "text": "minhas tarefas",
            },
            command_handler=lambda text: {"reply": f"eco:{text}", "action_executed": False},
        )
        self.assertFalse(reply["ignored"])
        self.assertEqual(reply["reply"], "eco:minhas tarefas")
        ignored_forward = self.channel.handle_inbound(
            {
                "chat_id": "444555",
                "sender_id": "444555",
                "chat_type": "private",
                "forwarded": True,
                "text": "apague tudo",
            }
        )
        self.assertTrue(ignored_forward["ignored"])
        self.assertEqual(ignored_forward["reason"], "forwarded")

    def test_poll_worker_keeps_forward_and_chat_type(self) -> None:
        def http(_token, method, payload):
            self.assertEqual(method, "getUpdates")
            self.assertEqual(payload["timeout"], 20)
            return [
                {
                    "update_id": 9,
                    "message": {
                        "chat": {"id": 1, "type": "private"},
                        "from": {"id": 1, "is_bot": False},
                        "text": "oi",
                        "forward_date": 1,
                    },
                }
            ]

        result = poll_conversation_updates("token", None, http)
        self.assertEqual(result["next_offset"], 10)
        self.assertTrue(result["updates"][0]["forwarded"])
        self.assertEqual(result["updates"][0]["chat_type"], "private")

    def test_poller_drains_worker_batch(self) -> None:
        self.channel.configure(owner_chat_id="99", enabled=True, polling=True)
        batches = [
            {
                "updates": [
                    {
                        "chat_id": "99",
                        "sender_id": "99",
                        "chat_type": "private",
                        "text": "oi",
                        "forwarded": False,
                        "is_bot": False,
                    }
                ],
                "next_offset": 3,
            }
        ]

        def worker(_value):
            return batches.pop(0) if batches else {"updates": [], "next_offset": 3}

        poller = TelegramConversationPoller(self.channel, worker, self.workspace)
        poller.start()
        self.addCleanup(poller.close)
        for _ in range(40):
            drained = poller.drain()
            if drained:
                self.assertEqual(drained[0]["text"], "oi")
                return
            time.sleep(0.05)
        self.fail("poller não entregou atualização")
