from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from urllib.request import Request, urlopen

from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.local_api import LocalApiServer
from jarvis_core.runtime import CoreRuntime
from jarvis_core.session_summary import SessionSummaryError, summarize_session
from jarvis_core.storage import SQLiteRuntimeStore


def _api(url: str, token: str, method: str, path: str, body=None) -> tuple[int, dict]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = Request(f"{url}{path}", data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


class SessionSummaryTests(unittest.TestCase):
    def test_threshold_keeps_recent_verbatim_and_masks_secrets(self) -> None:
        short = [
            {"id": "1", "role": "user", "content": "Oi"},
            {"id": "2", "role": "assistant", "content": "Olá!"},
        ]
        res_short = summarize_session(short, token_threshold=500, keep_recent=4)
        self.assertFalse(res_short["needs_summary"])
        self.assertTrue(res_short["history_preserved"])
        self.assertEqual(res_short["summarized_count"], 0)
        self.assertEqual(res_short["kept_recent_count"], 2)

        long_msgs = []
        for idx in range(10):
            secret_suffix = (
                " token ghp_1234567890abcdef1234567890abcdef123456"
                if idx == 1
                else ""
            )
            long_msgs.append(
                {
                    "id": f"m{idx}",
                    "role": "user" if idx % 2 == 0 else "assistant",
                    "content": (f"Mensagem extensa {idx} sobre arquitetura local " * 6)
                    + secret_suffix,
                }
            )
        res_long = summarize_session(
            long_msgs,
            token_threshold=128,
            keep_recent=3,
            max_summary_chars=2400,
        )
        self.assertTrue(res_long["needs_summary"])
        self.assertTrue(res_long["history_preserved"])
        self.assertEqual(res_long["total_messages"], 10)
        self.assertEqual(res_long["summarized_count"], 7)
        self.assertEqual(res_long["kept_recent_count"], 3)
        self.assertGreaterEqual(res_long["redactions_count"], 1)
        self.assertNotIn("ghp_1234567890abcdef1234567890abcdef123456", res_long["summary_text"])
        self.assertEqual(
            [m["id"] for m in res_long["recent_messages"]],
            ["m7", "m8", "m9"],
        )

        with self.assertRaises(SessionSummaryError):
            summarize_session(short, token_threshold=True)  # type: ignore[arg-type]

    def test_http_endpoint_never_mutates_sqlite_message_history(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        workspace = Path(tmp.name).resolve() / "ws"
        workspace.mkdir()
        db_path = workspace / "rt.sqlite3"
        store = SQLiteRuntimeStore(db_path)
        registry = CapabilityRegistry([])
        runtime = CoreRuntime(registry, store=store)

        for i in range(6):
            runtime.process_turn(
                f"Turn {i}: discutindo planejamento local e arquitetura solar " * 5
            )

        with closing(sqlite3.connect(db_path)) as conn:
            before_rows = conn.execute(
                "SELECT id, content FROM messages ORDER BY rowid ASC"
            ).fetchall()
        self.assertEqual(len(before_rows), 12)

        server = LocalApiServer(runtime, registry)
        server.start()
        self.addCleanup(server.stop)

        code, out = _api(
            server.url,
            server.token,
            "POST",
            "/v1/conversation/summary",
            {"token_threshold": 128, "keep_recent": 4, "limit": 50},
        )
        self.assertEqual(code, 200)
        self.assertTrue(out["history_preserved"])
        self.assertTrue(out["needs_summary"])
        self.assertEqual(out["total_messages"], 12)
        self.assertEqual(out["summarized_count"], 8)
        self.assertEqual(out["kept_recent_count"], 4)

        with closing(sqlite3.connect(db_path)) as conn:
            after_rows = conn.execute(
                "SELECT id, content FROM messages ORDER BY rowid ASC"
            ).fetchall()
        self.assertEqual(before_rows, after_rows)


if __name__ == "__main__":
    unittest.main()
