"""Sincronização ao vivo com HTTP e cofre falsos; sem contas reais."""

from __future__ import annotations

from jarvis_core.connector_live import ConnectorLiveError, ConnectorLiveService, RateLimited
from jarvis_core.connector_sync import ConnectorSyncEngine
from regression_helpers import OfflineCase

TOKEN = {
    "access_token": "tok",
    "refresh_token": "r",
    "client_id": "x.apps.googleusercontent.com",
    "expires_at": 99999,
}


class FakeVault:
    def __init__(self):
        self.data = None

    def backend(self):
        return self

    def save_secret(self, payload):
        self.data = dict(payload)

    def load_secret(self):
        return None if self.data is None else dict(self.data)

    def forget_secret(self):
        self.data = None


class ConnectorLiveTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.engine = ConnectorSyncEngine(self.root)
        self.vaults = {
            "gmail": FakeVault(),
            "google_drive": FakeVault(),
            "notion": FakeVault(),
        }

        def http(method, url, *, token, body=None, extra_headers=None, opener=None):
            if "gmail.googleapis.com" in url and "/messages?" in url:
                return 200, {"messages": [{"id": "m1"}], "nextPageToken": None}
            if "gmail.googleapis.com" in url and "/messages/" in url:
                return 200, {
                    "id": "m1",
                    "snippet": "ola",
                    "payload": {
                        "headers": [
                            {"name": "Subject", "value": "Oi"},
                            {"name": "From", "value": "a@b.c"},
                        ]
                    },
                }
            if "drive/v3/files" in url:
                return 200, {
                    "files": [
                        {
                            "id": "f1",
                            "name": "nota.txt",
                            "parents": ["folder1"],
                            "size": "12",
                            "modifiedTime": "2026-01-01",
                        }
                    ]
                }
            if "databases/" in url:
                return 200, {
                    "results": [
                        {
                            "id": "p1",
                            "properties": {},
                            "url": "https://notion.so/p1",
                            "parent": {"database_id": "db1"},
                        }
                    ],
                    "has_more": False,
                }
            if "/pages/" in url:
                return 200, {
                    "id": "page1",
                    "properties": {},
                    "url": "https://notion.so/page1",
                }
            raise AssertionError(url)

        self.service = ConnectorLiveService(
            self.root, self.engine, vaults=self.vaults, http=http, clock=lambda: 10_000.0
        )

    def test_gmail_sync_pages_and_stores_untrusted_items(self):
        self.vaults["gmail"].save_secret(TOKEN)
        stats = self.service.sync("gmail", max_pages=2)
        self.assertGreaterEqual(stats["added"] + stats["unchanged"] + stats["updated"], 1)
        items = self.engine.list_items(self.service._connector_id("gmail"), limit=5)
        self.assertTrue(items)
        self.assertTrue(items[0]["untrusted_content"])

    def test_drive_requires_allowlist_and_syncs(self):
        self.vaults["google_drive"].save_secret(TOKEN)
        with self.assertRaises(ConnectorLiveError):
            self.service.sync("google_drive")
        self.service.configure_targets({"drive_folders": ["folder1"], "interval_minutes": 60})
        stats = self.service.sync("google_drive", max_pages=2)
        self.assertGreaterEqual(stats["added"] + stats["unchanged"] + stats["updated"], 1)

    def test_notion_sync_and_rate_limit(self):
        self.service.connect_notion({"token": "secret_notion_token_value_123"})
        self.service.configure_targets(
            {"notion_databases": ["db1"], "notion_pages": [], "interval_minutes": 30}
        )
        stats = self.service.sync("notion", max_pages=2)
        self.assertGreaterEqual(stats["added"] + stats["unchanged"] + stats["updated"], 1)

        def limited(*_a, **_k):
            raise RateLimited(12)

        self.service._http = limited
        with self.assertRaises(ConnectorLiveError):
            self.service.sync("notion")

    def test_periodic_tick_is_opt_in(self):
        self.assertIsNone(self.service.tick())
        self.vaults["gmail"].save_secret(TOKEN)
        self.service.set_periodic(True)
        result = self.service.tick()
        self.assertEqual(result["kind"], "gmail")
