from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.connector_sync import ConnectorSyncEngine
from jarvis_core.local_api import LocalApiServer
from jarvis_core.music_connectors import (
    MusicConnectorError,
    sync_music_history,
    validate_music_url,
    validate_spotify_scopes,
)
from jarvis_core.runtime import CoreRuntime
from regression_helpers import proposal


def _api(url: str, token: str, method: str, path: str, body=None) -> tuple[int, dict]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = Request(f"{url}{path}", data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


class MusicConnectorsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.workspace = Path(self.tmp.name).resolve() / "ws"
        self.workspace.mkdir()
        self.engine = ConnectorSyncEngine(self.workspace)

    def test_scopes_urls_history_and_http_snapshot(self) -> None:
        self.assertEqual(
            validate_spotify_scopes(["user-read-recently-played", "user-read-currently-playing"]),
            ["user-read-recently-played", "user-read-currently-playing"],
        )
        for bad_scopes in (
            ["user-modify-playback-state"],
            ["user-read-recently-played", "playlist-modify-private"],
            [],
        ):
            with self.assertRaises(MusicConnectorError):
                validate_spotify_scopes(bad_scopes)

        self.assertEqual(
            validate_music_url("https://api.spotify.com/v1/me/player/recently-played"),
            "https://api.spotify.com/v1/me/player/recently-played",
        )
        self.assertEqual(
            validate_music_url("https://api.music.apple.com/v1/me/recent/played/tracks"),
            "https://api.music.apple.com/v1/me/recent/played/tracks",
        )
        with self.assertRaises(MusicConnectorError):
            validate_music_url("https://evil.example.com/v1/me/player")

        rev = self.engine.prepare("register", {"kind": "spotify", "account_label": "conta@spotify"})
        cid = self.engine(
            proposal(
                "connectors",
                "register",
                {k: rev[k] for k in ("request_id", "payload_hash")},
            )
        ).evidence["connector_id"]

        stats = sync_music_history(
            self.engine,
            cid,
            lambda _c: {
                "tracks": [
                    {
                        "id": "tr-1",
                        "title": "Garota de Ipanema",
                        "artist": "Tom Jobim",
                        "album": "Getz/Gilberto",
                        "is_playing": True,
                        "played_at": "2026-11-29T13:00:00Z",
                    },
                    {
                        "id": "tr-2",
                        "title": "Construção",
                        "artist": "Chico Buarque",
                        "is_playing": False,
                        "played_at": "2026-11-29T12:40:00Z",
                    },
                ],
                "next_cursor": "",
            },
        )
        self.assertTrue(stats["read_only"])
        self.assertEqual(stats["added"], 2)

        registry = CapabilityRegistry(["connectors"])
        registry.publish(CapabilityStatus("connectors", CapabilityState.READY, "Ok"))
        runtime = CoreRuntime(registry)
        server = LocalApiServer(runtime, registry, connectors=self.engine)
        server.start()
        self.addCleanup(server.stop)

        code, snap = _api(
            server.url,
            server.token,
            "POST",
            "/v1/connectors/music/snapshot",
            {"connector_id": cid, "limit": 10},
        )
        self.assertEqual(code, 200)
        self.assertTrue(snap["read_only"])
        self.assertEqual(snap["total"], 2)
        self.assertIsNotNone(snap["now_playing"])
        self.assertEqual(snap["now_playing"]["title"], "Garota de Ipanema")


if __name__ == "__main__":
    unittest.main()
