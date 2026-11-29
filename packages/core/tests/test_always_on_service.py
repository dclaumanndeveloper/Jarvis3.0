from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.always_on_service import AlwaysOnService, AlwaysOnServiceError
from jarvis_core.autonomy import Autonomy
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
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


class AlwaysOnServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.workspace = Path(self._tmp.name).resolve() / "ws"
        self.workspace.mkdir()
        self.now = 1_764_410_000.0
        self.autonomy = Autonomy(self.workspace)

    def test_enable_restart_persistence_and_stop_all(self) -> None:
        ops: list[tuple[str, dict]] = []
        svc = AlwaysOnService(
            self.workspace,
            autonomy=self.autonomy,
            service_runner=lambda op, cfg: ops.append((op, cfg)),
            clock=lambda: self.now,
        )
        self.assertFalse(svc.status()["enabled"])
        self.assertEqual(svc.status()["state"], "stopped")

        rev = svc.prepare("enable", {"channels": ["telegram", "webchat"]})
        self.assertEqual(rev["preview"]["action"], "enable")
        self.assertFalse(rev["preview"]["backup_included"])
        # Confirm wrong hash fails
        with self.assertRaises(AlwaysOnServiceError):
            svc.confirm(rev["request_id"], "wrong")

        confirmed = svc.confirm(rev["request_id"], rev["payload_hash"])
        self.assertTrue(confirmed["enabled"])
        self.assertEqual(confirmed["state"], "running")
        self.assertEqual(ops[-1][0], "install")

        # Single-use token cannot be replayed
        with self.assertRaises(AlwaysOnServiceError):
            svc.confirm(rev["request_id"], rev["payload_hash"])

        # Simulate process restart: new instance preserves running state
        restarted = AlwaysOnService(self.workspace, autonomy=self.autonomy)
        self.assertTrue(restarted.status()["enabled"])
        self.assertEqual(restarted.status()["state"], "running")
        self.assertTrue(restarted.status()["restart_survives"])

        # Always-on machine state stays outside ZIP backups
        backups = LocalBackupService(self.workspace)
        dest = self.workspace / "backup-ao.zip"
        backups.create(dest)
        self.assertNotIn("always-on-service.json", backups.preview(dest)["files"])

        # Stop-all kills service + autonomy immediately and persists stopped state
        stopped = svc.stop_all("emergency_button")
        self.assertFalse(stopped["enabled"])
        self.assertEqual(stopped["state"], "stopped")
        self.assertEqual(ops[-1][0], "stop")
        self.assertFalse(self.autonomy.snapshot()["enabled"])

        restarted_after_stop = AlwaysOnService(self.workspace)
        self.assertFalse(restarted_after_stop.status()["enabled"])
        self.assertEqual(restarted_after_stop.status()["state"], "stopped")

    def test_http_routes(self) -> None:
        backups = LocalBackupService(self.workspace)
        registry = CapabilityRegistry(["routines"])
        registry.publish(CapabilityStatus("routines", CapabilityState.READY, "Ok"))
        runtime = CoreRuntime(registry)
        server = LocalApiServer(
            runtime, registry, backups=backups, autonomy=self.autonomy
        )
        server.start()
        self.addCleanup(server.stop)

        code, initial = _api(server.url, server.token, "GET", "/v1/service/always-on")
        self.assertEqual(code, 200)
        self.assertFalse(initial["enabled"])

        code, rev = _api(
            server.url,
            server.token,
            "POST",
            "/v1/service/always-on/preview",
            {"action": "enable", "channels": ["webchat"]},
        )
        self.assertEqual(code, 200)

        code, active = _api(
            server.url,
            server.token,
            "POST",
            "/v1/service/always-on/confirm",
            {"request_id": rev["request_id"], "payload_hash": rev["payload_hash"]},
        )
        self.assertEqual(code, 200)
        self.assertTrue(active["enabled"])

        code, killed = _api(
            server.url,
            server.token,
            "POST",
            "/v1/service/always-on/stop",
            {"reason": "panel_stop"},
        )
        self.assertEqual(code, 200)
        self.assertFalse(killed["enabled"])
        self.assertFalse(self.autonomy.snapshot()["enabled"])


if __name__ == "__main__":
    unittest.main()
