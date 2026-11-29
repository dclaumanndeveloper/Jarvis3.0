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
from jarvis_core.signal_channel import (
    SignalChannel,
    SignalChannelError,
    validate_signal_bridge_url,
)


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


class SignalChannelTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.workspace = Path(self._tmp.name).resolve() / "ws"
        self.workspace.mkdir()
        self.autonomy = Autonomy(self.workspace)

    def test_signal_loopback_owner_gate_and_autonomy(self) -> None:
        self.assertEqual(
            validate_signal_bridge_url("http://127.0.0.1:8080/"),
            "http://127.0.0.1:8080",
        )
        with self.assertRaises(SignalChannelError):
            validate_signal_bridge_url("https://signal.example.com:8080")
        with self.assertRaises(SignalChannelError):
            validate_signal_bridge_url("http://192.168.1.10:8080")

        sent: list[dict] = []
        executed: list[dict] = []
        ch = SignalChannel(self.workspace, autonomy=self.autonomy, send_fn=lambda m: sent.append(m))
        with self.assertRaises(SignalChannelError):
            ch.configure(owner_phone="invalid")

        cfg = ch.configure(
            owner_phone="+5511999998888",
            enabled=True,
            owner_autonomy_enabled=True,
        )
        self.assertTrue(cfg["owner_id_masked"].endswith("8888"))

        stranger = ch.handle_inbound(
            {"envelope": {"sourceNumber": "+5511000000000", "dataMessage": {"message": "oi"}}}
        )
        self.assertTrue(stranger["ignored"])
        self.assertEqual(sent, [])

        res = ch.handle_inbound(
            {
                "envelope": {
                    "sourceNumber": "+5511999998888",
                    "dataMessage": {"message": "anote token sk-secret1234567890abcd"},
                },
                "requested_action": {"capability": "notes", "action": "create"},
            },
            executor=lambda req: executed.append(req),
        )
        self.assertFalse(res["ignored"])
        self.assertTrue(res["action_executed"])
        self.assertNotIn("sk-secret1234567890abcd", res["masked_text"])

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
            "/v1/channels/signal/configure",
            {"owner_phone": "+5511912345678", "enabled": True},
        )
        self.assertEqual(code, 200)
        self.assertTrue(cfg["enabled"])

        code, out = _api(
            server.url,
            server.token,
            "POST",
            "/v1/channels/signal/inbound",
            {"envelope": {"source": "+5511912345678", "dataMessage": {"message": "olá Signal"}}},
        )
        self.assertEqual(code, 200)
        self.assertFalse(out["ignored"])

        code, st = _api(server.url, server.token, "GET", "/v1/channels/signal")
        self.assertEqual(code, 200)
        self.assertEqual(st["handled_count"], 1)


if __name__ == "__main__":
    unittest.main()
