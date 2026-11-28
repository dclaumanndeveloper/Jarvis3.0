"""Phase 16.5: open one exact YouTube video from a link you typed, after review."""

from unittest.mock import patch

from jarvis_core import media_worker
from jarvis_core.conversation_commands import ConversationCommands
from jarvis_core.media import MediaControl, youtube_video_id
from jarvis_core.receipts import EffectState
from regression_helpers import OfflineCase, proposal
from test_media import FakeEndpoint, registry

VIDEO = "dQw4w9WgXcQ"


class VideoEndpoint(FakeEndpoint):
    def __call__(self, value):
        if value["action"] == "open_video":
            self.calls.append(dict(value))
            return {"ok": True}
        return super().__call__(value)


class LinkTests(OfflineCase):
    def test_only_one_video_id_of_a_youtube_link_is_taken(self):
        for text in (
            f"https://www.youtube.com/watch?v={VIDEO}",
            f"tocar o vídeo https://youtu.be/{VIDEO}?t=42",
            f"https://m.youtube.com/watch?feature=share&v={VIDEO}&list=x",
            f"https://www.youtube.com/shorts/{VIDEO}",
        ):
            with self.subTest(text=text):
                self.assertEqual(youtube_video_id(text), VIDEO)
        for text in (
            f"http://www.youtube.com/watch?v={VIDEO}",
            f"https://youtube.com.evil.example/watch?v={VIDEO}",
            f"https://www.youtube.com/watch?v={VIDEO}x",
            "https://www.youtube.com/watch?v=short",
            f"https://youtu.be/{VIDEO} https://youtu.be/aaaaaaaaaaa",
            "tocar música Hey Jude",
        ):
            with self.subTest(text=text):
                self.assertIsNone(youtube_video_id(text))


class ConversationTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.registry = registry("media", "commands")
        self.endpoint = VideoEndpoint()
        self.media = MediaControl(self.registry, worker=self.endpoint, platform="win32")
        self.commands = ConversationCommands(
            self.root, self.registry, None, None, None, media=self.media
        )

    def test_a_typed_link_becomes_a_reviewed_opening_of_that_video_only(self):
        outcome = self.commands.prepare(f"tocar o vídeo https://youtu.be/{VIDEO}?t=42")
        self.assertEqual(outcome["review"]["action"], "open_video")
        self.assertEqual(
            outcome["review"]["data"]["url"], f"https://www.youtube.com/watch?v={VIDEO}"
        )
        self.assertEqual(self.endpoint.calls, [], "reviewing opens nothing")
        review = outcome["review"]
        receipt = self.commands(
            proposal(
                "commands",
                "apply",
                {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
            )
        )
        self.assertEqual(receipt.state, EffectState.DISPATCHED)
        self.assertEqual(self.endpoint.calls, [{"action": "open_video", "video_id": VIDEO}])
        self.assertEqual(
            self.commands.prepare("tocar vídeo aula de Rust")["review"]["action"], "open_search"
        )
        for bad in (
            {"video_id": "x"},
            {"video_id": VIDEO, "url": "https://example.com"},
            {"video_id": VIDEO + "/.."},
        ):
            with self.subTest(bad=bad):
                self.assertEqual(
                    self.media(proposal("media", "open_video", bad)).state, EffectState.FAILED
                )


class WorkerTests(OfflineCase):
    def test_the_worker_opens_only_the_fixed_watch_address(self):
        opened = []
        with (
            patch.object(media_worker.sys, "platform", "win32"),
            patch.object(
                media_worker.os, "startfile", create=True, side_effect=lambda *a: opened.append(a)
            ),
        ):
            self.assertEqual(
                media_worker.operate({"action": "open_video", "video_id": VIDEO}), {"ok": True}
            )
            self.assertEqual(opened, [(f"https://www.youtube.com/watch?v={VIDEO}",)])
            for bad in (
                {"action": "open_video", "video_id": "a&b=cdefghi"},
                {"action": "open_video", "video_id": VIDEO, "x": 1},
            ):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    media_worker.operate(bad)
        self.assertEqual(len(opened), 1)
