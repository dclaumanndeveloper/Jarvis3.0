from pathlib import Path
import json
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.local_api import LocalApiError, LocalApiServer
from jarvis_core.runtime import CoreRuntime
from jarvis_core.receipts import EffectState, ExecutionReceipt


class LocalApiTests(unittest.TestCase):
    def setUp(self):
        self.capabilities = CapabilityRegistry(["voice", "notes"])
        self.capabilities.publish(CapabilityStatus("voice", CapabilityState.DEGRADED, "Microfone ausente."))
        self.capabilities.publish(CapabilityStatus("notes", CapabilityState.READY, "Notas locais."))
        self.calls = []
        runtime = CoreRuntime(self.capabilities)
        runtime.register_executor("notes", self._save_note)
        self.server = LocalApiServer(runtime, self.capabilities)
        self.server.start()

    def tearDown(self):
        self.server.stop()

    def _save_note(self, proposal):
        self.calls.append(proposal)
        return ExecutionReceipt(EffectState.CONFIRMED, "Nota local salva.", {"state_verified": True})

    def request(self, path, *, method="GET", token=None, payload=None):
        body = None if payload is None else json.dumps(payload).encode()
        headers = {} if token is None else {"Authorization": f"Bearer {token}"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = Request(self.server.url + path, data=body, method=method, headers=headers)
        with urlopen(request, timeout=2) as response:
            return response.status, json.loads(response.read())

    def test_all_routes_require_the_ephemeral_token(self):
        with self.assertRaises(HTTPError) as raised:
            self.request("/v1/health")

        self.assertEqual(raised.exception.code, 401)

    def test_health_exposes_capability_state_after_authentication(self):
        status, body = self.request("/v1/health", token=self.server.token)

        self.assertEqual(status, 200)
        self.assertEqual(next(item for item in body["capabilities"] if item["name"] == "voice")["state"], "degraded")

    def test_turn_endpoint_returns_a_deterministic_response_and_persists_history(self):
        status, body = self.request("/v1/turns", method="POST", token=self.server.token, payload={"text": "olá"})

        self.assertEqual(status, 201)
        self.assertEqual(body["status"], "responded")
        self.assertEqual(body["response"]["role"], "assistant")
        self.assertIn("nenhuma ação externa", body["response"]["content"])
        status, history = self.request("/v1/conversation", token=self.server.token)
        self.assertEqual(status, 200)
        self.assertEqual([message["role"] for message in history["messages"]], ["user", "assistant"])

    def test_rejects_non_loopback_bind_address(self):
        with self.assertRaises(LocalApiError):
            LocalApiServer(CoreRuntime(self.capabilities), self.capabilities, host="0.0.0.0")

    def test_note_is_saved_only_after_separate_confirmation(self):
        status, proposal = self.request(
            "/v1/note-proposals", method="POST", token=self.server.token, payload={"content": "comprar café"}
        )
        self.assertEqual(status, 201)
        self.assertEqual(self.calls, [])
        self.assertNotIn("content", proposal["proposal"])

        status, receipt = self.request(
            f"/v1/note-proposals/{proposal['approval_id']}/confirm",
            method="POST", token=self.server.token, payload={"token": proposal["token"]},
        )
        self.assertEqual(status, 200)
        self.assertEqual(receipt["state"], "confirmed")
        self.assertEqual(len(self.calls), 1)
