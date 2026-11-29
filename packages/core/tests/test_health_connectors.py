from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.connector_sync import ConnectorSyncEngine
from jarvis_core.health_connectors import (
    HealthConnectorError,
    sync_oura_metrics,
    sync_strava_activities,
    validate_health_api_url,
    validate_oura_scopes,
    validate_strava_scopes,
)
from jarvis_core.local_api import LocalApiServer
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


class HealthConnectorsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.workspace = Path(self.tmp.name).resolve() / "ws"
        self.workspace.mkdir()
        self.engine = ConnectorSyncEngine(self.workspace)

    def _register(self, kind: str, label: str) -> str:
        rev = self.engine.prepare("register", {"kind": kind, "account_label": label})
        return self.engine(
            proposal(
                "connectors",
                "register",
                {k: rev[k] for k in ("request_id", "payload_hash")},
            )
        ).evidence["connector_id"]

    def test_scopes_urls_oura_strava_and_side_by_side_overview(self) -> None:
        self.assertEqual(
            validate_oura_scopes(["daily", "sleep", "readiness"]),
            ["daily", "sleep", "readiness"],
        )
        with self.assertRaises(HealthConnectorError):
            validate_oura_scopes(["email"])

        self.assertEqual(
            validate_strava_scopes(["read", "activity:read"]),
            ["read", "activity:read"],
        )
        for bad_scopes in (["activity:write"], ["read", "profile:write"], []):
            with self.assertRaises(HealthConnectorError):
                validate_strava_scopes(bad_scopes)

        self.assertEqual(
            validate_health_api_url("https://api.ouraring.com/v2/usercollection/daily_sleep"),
            "https://api.ouraring.com/v2/usercollection/daily_sleep",
        )
        self.assertEqual(
            validate_health_api_url("https://www.strava.com/api/v3/athlete/activities"),
            "https://www.strava.com/api/v3/athlete/activities",
        )
        with self.assertRaises(HealthConnectorError):
            validate_health_api_url("https://127.0.0.1/api/v3/athlete")

        oid = self._register("oura", "anel@oura")
        sid = self._register("strava", "atleta@strava")

        oura_res = sync_oura_metrics(
            self.engine,
            oid,
            lambda _c: {
                "data": [
                    {
                        "id": "oura-1",
                        "day": "2026-11-29",
                        "metric_kind": "sleep",
                        "score": 88,
                        "summary": "7h45m de sono reparador",
                    }
                ],
                "next_token": "oura-t1",
            },
        )
        self.assertTrue(oura_res["read_only"])
        self.assertEqual(oura_res["added"], 1)

        strava_res = sync_strava_activities(
            self.engine,
            sid,
            lambda _c: {
                "activities": [
                    {
                        "id": "strava-10",
                        "name": "Corrida matinal no parque",
                        "type": "Run",
                        "distance_m": 6200,
                        "moving_time_s": 1950,
                        "start_date": "2026-11-29T07:00:00Z",
                    }
                ],
                "next_cursor": "",
            },
        )
        self.assertTrue(strava_res["read_only"])
        self.assertEqual(strava_res["added"], 1)

        registry = CapabilityRegistry(["connectors"])
        registry.publish(CapabilityStatus("connectors", CapabilityState.READY, "Ok"))
        runtime = CoreRuntime(registry)
        backups = LocalBackupService(self.workspace)
        server = LocalApiServer(
            runtime,
            registry,
            backups=backups,
            connectors=self.engine,
        )
        server.start()
        self.addCleanup(server.stop)

        code, out = _api(
            server.url,
            server.token,
            "GET",
            "/v1/connectors/health/overview?limit=20",
        )
        self.assertEqual(code, 200)
        self.assertTrue(out["read_only"])
        self.assertFalse(out["auto_merged"])
        self.assertTrue(out["untrusted_content"])
        self.assertEqual(len(out["oura_metrics"]), 1)
        self.assertEqual(len(out["strava_activities"]), 1)
        self.assertEqual(out["local_workouts"], [])


if __name__ == "__main__":
    unittest.main()
