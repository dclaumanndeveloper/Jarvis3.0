from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.autonomy import Autonomy
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.conversation import DeterministicResponder
from jarvis_core.local_api import LocalApiServer
from jarvis_core.runtime import CoreRuntime
from jarvis_core.teams_channel import TeamsChannel, TeamsChannelError, validate_teams_service_url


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


class TeamsChannelTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.workspace = Path(self._tmp.name).resolve() / "ws"
        self.workspace.mkdir()
        self.autonomy = Autonomy(self.workspace)

    def test_teams_ssrf_owner_gate_and_autonomy(self) -> None:
        self.assertEqual(
            validate_teams_service_url("https://smba.trafficmanager.net/amer/"),
            "https://smba.trafficmanager.net/amer/",
        )
        self.assertEqual(
            validate_teams_service_url("https://directline.botframework.com/v3/"),
            "https://directline.botframework.com/v3/",
        )
        with self.assertRaises(TeamsChannelError):
            validate_teams_service_url("https://127.0.0.1/v3/")
        with self.assertRaises(TeamsChannelError):
            validate_teams_service_url("https://evil.example.com/amer/")

        sent: list[dict] = []
        executed: list[dict] = []
        ch = TeamsChannel(self.workspace, autonomy=self.autonomy, send_fn=lambda m: sent.append(m))
        with self.assertRaises(TeamsChannelError):
            ch.configure(owner_user_id="x")

        cfg = ch.configure(
            owner_user_id="aad-user-0001-9999",
            enabled=True,
            owner_autonomy_enabled=True,
        )
        self.assertTrue(cfg["owner_id_masked"].endswith("9999"))

        stranger = ch.handle_inbound(
            {"from": {"aadObjectId": "aad-stranger-1111"}, "text": "oi"}
        )
        self.assertTrue(stranger["ignored"])
        self.assertEqual(sent, [])

        res = ch.handle_inbound(
            {
                "from": {"aadObjectId": "aad-user-0001-9999"},
                "conversation": {"id": "19:meeting_abc@thread.v2"},
                "text": "anote token sk-secret1234567890abcd",
                "requested_action": {"capability": "notes", "action": "create"},
            },
            executor=lambda req: executed.append(req),
        )
        self.assertFalse(res["ignored"])
        self.assertTrue(res["action_executed"])
        self.assertNotIn("sk-secret1234567890abcd", res["masked_text"])
        self.assertEqual(sent[0]["conversation_id"], "19:meeting_abc@thread.v2")

    def test_http_routes(self) -> None:
        registry = CapabilityRegistry(["notes"])
        registry.publish(CapabilityStatus("notes", CapabilityState.READY, "Ok"))
        runtime = CoreRuntime(registry, responder=DeterministicResponder(registry))
        backups = LocalBackupService(self.workspace)
        server = LocalApiServer(runtime, registry, backups=backups, autonomy=self.autonomy)
        server.start()
        self.addCleanup(server.stop)

        code, cfg = _api(
            server.url,
            server.token,
            "POST",
            "/v1/channels/teams/configure",
            {"owner_user_id": "aad-user-0001-9999", "enabled": True},
        )
        self.assertEqual(code, 200)
        self.assertTrue(cfg["enabled"])

        code, out = _api(
            server.url,
            server.token,
            "POST",
            "/v1/channels/teams/inbound",
            {"from": {"aadObjectId": "aad-user-0001-9999"}, "text": "olá Teams"},
        )
        self.assertEqual(code, 200)
        self.assertFalse(out["ignored"])

        code, st = _api(server.url, server.token, "GET", "/v1/channels/teams")
        self.assertEqual(code, 200)
        self.assertEqual(st["handled_count"], 1)


if __name__ == "__main__":
    unittest.main()
