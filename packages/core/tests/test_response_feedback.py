"""Testes sintéticos do feedback explícito 👍/👎 por resposta (Fase 17.6)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.conversation import ConversationRole
from jarvis_core.local_api import LocalApiServer
from jarvis_core.response_feedback import FILE_NAME, FeedbackError, ResponseFeedbackStore
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore


class ResponseFeedbackTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.root = Path(self._tempdir.name).resolve()

    def test_validates_assistant_message_masks_reason_and_updates_without_turn_injection(self):
        proj_a = self.root / "proj-a"
        proj_b = self.root / "proj-b"
        proj_a.mkdir()
        proj_b.mkdir()

        registry = CapabilityRegistry()
        rt_a = CoreRuntime(registry, store=SQLiteRuntimeStore(proj_a / "runtime.sqlite3"))
        turn1 = rt_a.process_turn("explique a arquitetura local")
        user_msg_id = rt_a.recent_messages()[0].id
        assistant_msg_id = turn1.response.id

        store_a = ResponseFeedbackStore(proj_a)
        with self.assertRaises(FeedbackError):
            store_a.record(rt_a, message_id="inexistente", verdict="up")
        with self.assertRaises(FeedbackError):
            store_a.record(rt_a, message_id=user_msg_id, verdict="up")
        with self.assertRaises(FeedbackError):
            store_a.record(rt_a, message_id=assistant_msg_id, verdict="maybe")
        with self.assertRaises(FeedbackError):
            store_a.record(rt_a, message_id=assistant_msg_id, verdict="down", reason="x" * 281)

        snap_down = store_a.record(
            rt_a,
            message_id=assistant_msg_id,
            verdict="down",
            reason="Vazou cpf 111.444.777-35 e token sk-proj-" + "A" * 24,
        )
        self.assertEqual(snap_down["total"], 1)
        self.assertEqual(snap_down["down"], 1)
        self.assertEqual(snap_down["up"], 0)
        saved_reason = snap_down["by_message"][assistant_msg_id]["reason"]
        self.assertNotIn("111.444.777-35", saved_reason)
        self.assertNotIn("sk-proj-", saved_reason)

        # Updating same message toggles verdict instead of duplicating records.
        snap_up = store_a.record(
            rt_a, message_id=assistant_msg_id, verdict="up", reason="Resolvido"
        )
        self.assertEqual(snap_up["total"], 1)
        self.assertEqual(snap_up["up"], 1)
        self.assertEqual(snap_up["down"], 0)

        # Next turns never inject stored feedback text into messages or turn history.
        turn2 = rt_a.process_turn("qual o próximo passo?")
        self.assertNotIn("Resolvido", turn2.response.content)
        self.assertTrue(
            all("Resolvido" not in item.content for item in rt_a.recent_messages(100))
        )

        # Project B cannot rate Project A messages or read Project A feedback.
        rt_b = CoreRuntime(registry, store=SQLiteRuntimeStore(proj_b / "runtime.sqlite3"))
        store_b = ResponseFeedbackStore(proj_b)
        self.assertEqual(store_b.snapshot()["total"], 0)
        with self.assertRaises(FeedbackError):
            store_b.record(rt_b, message_id=assistant_msg_id, verdict="up")

    def test_backup_roundtrip_and_http_routes(self):
        proj = self.root / "projeto"
        proj.mkdir()
        registry = CapabilityRegistry()
        runtime = CoreRuntime(registry, store=SQLiteRuntimeStore(proj / "runtime.sqlite3"))
        res = runtime.process_turn("que horas são?")
        assistant_id = res.response.id
        self.assertEqual(res.response.role, ConversationRole.ASSISTANT)

        backups = LocalBackupService(proj)
        server = LocalApiServer(runtime, registry, backups=backups)
        server.start()
        self.addCleanup(server.stop)

        post_req = Request(
            server.url + "/v1/feedback",
            data=json.dumps(
                {
                    "message_id": assistant_id,
                    "verdict": "down",
                    "reason": "Faltou fuso horário · contato@exemplo.com",
                }
            ).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + server.token,
            },
        )
        with urlopen(post_req, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            posted = json.load(resp)
        self.assertEqual(posted["down"], 1)
        self.assertNotIn("contato@exemplo.com", posted["by_message"][assistant_id]["reason"])

        get_req = Request(
            server.url + "/v1/feedback",
            headers={"Authorization": "Bearer " + server.token},
        )
        with urlopen(get_req, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            fetched = json.load(resp)
        self.assertEqual(fetched["by_message"][assistant_id]["verdict"], "down")

        # Backup includes response-feedback.json cleanly and restore brings it back.
        archive_path = backups.create(self.root / "backup.zip")
        self.assertIn(FILE_NAME, backups.preview(archive_path)["files"])
        (proj / FILE_NAME).unlink()
        self.assertEqual(ResponseFeedbackStore(proj).snapshot()["total"], 0)
        backups.restore(archive_path)
        self.assertEqual(ResponseFeedbackStore(proj).snapshot()["down"], 1)

        bad_req = Request(
            server.url + "/v1/feedback",
            data=json.dumps({"message_id": "nao-existe", "verdict": "up"}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + server.token,
            },
        )
        with self.assertRaises(HTTPError) as ctx:
            urlopen(bad_req, timeout=5)
        try:
            self.assertEqual(ctx.exception.code, 422)
        finally:
            ctx.exception.close()


if __name__ == "__main__":
    unittest.main()
