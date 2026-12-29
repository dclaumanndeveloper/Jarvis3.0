"""Fase 1: Telegram, fuso, offset, briefing, sync extra e recuperação."""

from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from jarvis_core.always_on_service import write_windows_launcher
from jarvis_core.connector_periodic import ConnectorPeriodicService
from jarvis_core.connector_sync import ConnectorSyncEngine
from jarvis_core.local_zone import local_zone_name
from jarvis_core.telegram_channel import TelegramConversationChannel
from jarvis_core.telegram_poll import TelegramConversationPoller
from jarvis_core.telegram_worker import poll_conversation_updates


class Phase1AlwaysOnTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()

    def test_local_zone_is_iana(self) -> None:
        zone = local_zone_name()
        self.assertTrue(zone)
        self.assertNotIn("..", zone)

    def test_poller_keeps_offset_until_commit(self) -> None:
        channel = TelegramConversationChannel(self.root)
        channel.configure(owner_chat_id="99", enabled=True, polling=True)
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
                "next_offset": 7,
            }
        ]

        def worker(_value):
            return batches.pop(0) if batches else {"updates": [], "next_offset": 7}

        poller = TelegramConversationPoller(channel, worker, self.root)
        poller.start()
        self.addCleanup(poller.close)
        drained = []
        for _ in range(40):
            drained = poller.drain()
            if drained:
                break
            time.sleep(0.05)
        self.assertTrue(drained)
        self.assertIsNone(channel.status()["update_offset"])
        poller.commit_offset()
        self.assertEqual(channel.status()["update_offset"], 7)

    def test_poll_worker_keeps_voice_file_id(self) -> None:
        def http(_token, method, payload):
            self.assertEqual(method, "getUpdates")
            self.assertEqual(payload["limit"], 20)
            return [
                {
                    "update_id": 4,
                    "message": {
                        "chat": {"id": 1, "type": "private"},
                        "from": {"id": 1, "is_bot": False},
                        "voice": {"file_id": "voice-abc"},
                    },
                }
            ]

        result = poll_conversation_updates("token", None, http)
        self.assertEqual(result["updates"][0]["voice_file_id"], "voice-abc")

    def test_channel_records_zone_and_error(self) -> None:
        channel = TelegramConversationChannel(self.root)
        channel.set_time_zone("America/Sao_Paulo")
        channel.record_error("falha sintética")
        status = channel.status()
        self.assertEqual(status["time_zone"], "America/Sao_Paulo")
        self.assertEqual(status["last_error"], "falha sintética")

    def test_launcher_restarts_unless_stop_flag(self) -> None:
        launcher = write_windows_launcher(
            self.root, Path("/usr/bin/python3"), Path("/tmp/src")
        )
        text = launcher.read_text(encoding="utf-8")
        self.assertIn("always-on-stop.flag", text)
        self.assertIn("goto jarvis_loop", text)

    def test_periodic_feeds_sync_with_fake_http(self) -> None:
        engine = ConnectorSyncEngine(self.root)
        xml = (
            "<?xml version='1.0'?><rss><channel>"
            "<item><title>Nota</title><link>https://hnrss.org/a</link>"
            "<description>texto</description><guid>a</guid></item>"
            "</channel></rss>"
        )

        def http(method, url, token=""):
            self.assertEqual(method, "GET")
            return 200, xml

        service = ConnectorPeriodicService(self.root, engine, http=http)
        service.configure(
            {
                "feed_urls": ["https://hnrss.org/frontpage"],
                "interval_minutes": 60,
                "periodic": True,
            }
        )
        stats = service.sync("feeds")
        self.assertGreaterEqual(stats.get("added", 0) + stats.get("unchanged", 0), 1)
        self.assertTrue(service.status()["periodic"])
