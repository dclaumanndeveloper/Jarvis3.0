from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.channel_sessions import ChannelSessionError, ChannelSessionStore
from jarvis_core.local_api import LocalApiServer
from jarvis_core.runtime import CoreRuntime


def _api(url: str, token: str, method: str, path: str, body=None) -> tuple[int, dict]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = Request(f"{url}{path}", data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as err:
        with err:
            return err.code, json.loads(err.read().decode("utf-8"))


class ChannelSessionsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.workspace = Path(self._tmp.name).resolve() / "ws"
        self.workspace.mkdir()
        self.store = ChannelSessionStore(self.workspace)

    def test_cross_channel_continuity_and_strict_profile_isolation(self) -> None:
        sess = self.store.create_session(
            "profile_a", "desktop", title="Planejamento do dia"
        )
        sid = sess["id"]
        self.store.append_message(sid, "profile_a", "desktop", "user", "Abrir pauta")
        self.store.attach_reviewed_context(sid, "profile_a", "Contexto revisado do perfil A")

        # Link Telegram thread and continue the exact same session
        self.store.link_channel(sid, "profile_a", "telegram", "chat-987654")
        resolved = self.store.resolve_by_channel("profile_a", "telegram", "chat-987654")
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved["id"], sid)
        self.store.append_message(
            sid,
            "profile_a",
            "telegram",
            "user",
            "Continuando no Telegram com sk-secret1234567890abcd",
        )

        # Continue on Webchat too
        self.store.link_channel(sid, "profile_a", "webchat", "tab-42")
        self.store.append_message(sid, "profile_a", "webchat", "assistant", "Resumo pronto")

        full = self.store.get_session(sid, "profile_a")
        self.assertEqual(
            [m["channel"] for m in full["messages"]], ["desktop", "telegram", "webchat"]
        )
        self.assertNotIn("sk-secret1234567890abcd", full["messages"][1]["content"])
        self.assertTrue(full["messages"][1]["untrusted_content"])
        self.assertEqual(len(full["reviewed_contexts"]), 1)

        # Profile B is strictly isolated: cannot read, list, link, resolve, or append
        self.assertEqual(self.store.list_sessions("profile_b"), [])
        self.assertIsNone(
            self.store.resolve_by_channel("profile_b", "telegram", "chat-987654")
        )
        with self.assertRaises(ChannelSessionError):
            self.store.get_session(sid, "profile_b")
        with self.assertRaises(ChannelSessionError):
            self.store.append_message(sid, "profile_b", "webchat", "user", "Vazar")
        with self.assertRaises(ChannelSessionError):
            self.store.link_channel(sid, "profile_b", "webhook", "ext-1")
        with self.assertRaises(ChannelSessionError):
            self.store.attach_reviewed_context(sid, "profile_b", "Outro perfil")

    def test_backup_and_http_routes(self) -> None:
        backups = LocalBackupService(self.workspace)
        registry = CapabilityRegistry(["notes"])
        registry.publish(CapabilityStatus("notes", CapabilityState.READY, "Ok"))
        runtime = CoreRuntime(registry)
        server = LocalApiServer(runtime, registry, backups=backups)
        server.start()
        self.addCleanup(server.stop)

        code, created = _api(
            server.url,
            server.token,
            "POST",
            "/v1/channels/sessions",
            {
                "profile_id": "main_profile",
                "channel": "desktop",
                "title": "Conversa unificada",
            },
        )
        self.assertEqual(code, 201)
        sid = created["id"]

        code, msg = _api(
            server.url,
            server.token,
            "POST",
            "/v1/channels/sessions/message",
            {
                "session_id": sid,
                "profile_id": "main_profile",
                "channel": "webchat",
                "role": "user",
                "content": "Continuando pelo webchat",
            },
        )
        self.assertEqual(code, 201)
        self.assertEqual(msg["channel"], "webchat")

        # Cross-profile attempt via HTTP is rejected with 422
        code, blocked = _api(
            server.url,
            server.token,
            "POST",
            "/v1/channels/sessions/message",
            {
                "session_id": sid,
                "profile_id": "other_profile",
                "channel": "webchat",
                "role": "user",
                "content": "Invasão",
            },
        )
        self.assertEqual(code, 422)
        self.assertEqual(blocked["error"], "invalid_channel_session")

        code, listed = _api(
            server.url,
            server.token,
            "GET",
            "/v1/channels/sessions?profile_id=main_profile",
        )
        self.assertEqual(code, 200)
        self.assertEqual(len(listed["sessions"]), 1)

        code, other = _api(
            server.url,
            server.token,
            "GET",
            "/v1/channels/sessions?profile_id=other_profile",
        )
        self.assertEqual(code, 200)
        self.assertEqual(other["sessions"], [])

        dest = self.workspace / "backup-cs.zip"
        backups.create(dest)
        self.assertIn("channel-sessions.json", backups.preview(dest)["files"])


if __name__ == "__main__":
    unittest.main()
