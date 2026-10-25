from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.conversation import DeterministicResponder, LocalAIResponder
from jarvis_core.local_api import LocalApiError, LocalApiServer
from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.memory import LocalMemoryIndex
from jarvis_core.runtime import CoreRuntime
from jarvis_core.receipts import EffectState, ExecutionReceipt
from jarvis_core.tasks import LocalTaskExecutor
from jarvis_core.turns import ActionProposal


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

    def test_notes_can_be_listed_read_and_deleted_after_confirmation(self):
        with TemporaryDirectory() as temporary:
            notes = LocalNoteExecutor(Path(temporary).resolve())
            runtime = CoreRuntime(self.capabilities)
            runtime.register_executor("notes", notes)
            server = LocalApiServer(runtime, self.capabilities, notes=notes)
            server.start()
            try:
                def call(path, *, method="GET", payload=None):
                    body = None if payload is None else json.dumps(payload).encode()
                    headers = {"Authorization": f"Bearer {server.token}"}
                    if body is not None:
                        headers["Content-Type"] = "application/json"
                    with urlopen(Request(server.url + path, data=body, method=method, headers=headers), timeout=2) as response:
                        return response.status, json.loads(response.read())

                _, creation = call("/v1/note-proposals", method="POST", payload={"content": "ler amanhã"})
                call(f"/v1/note-proposals/{creation['approval_id']}/confirm", method="POST", payload={"token": creation["token"]})
                status, listed = call("/v1/notes")
                note_id = listed["notes"][0]["id"]
                self.assertEqual(status, 200)
                self.assertEqual(call(f"/v1/notes/{note_id}")[1]["content"], "ler amanhã")

                _, deletion = call("/v1/note-deletions", method="POST", payload={"note_id": note_id})
                call(f"/v1/note-deletions/{deletion['approval_id']}/confirm", method="POST", payload={"token": deletion["token"]})
                self.assertEqual(call("/v1/notes")[1]["notes"], [])
            finally:
                server.stop()

    def test_memory_search_rebuilds_a_local_snapshot_before_returning_results(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            capabilities = CapabilityRegistry(["notes", "tasks", "local_ai"])
            capabilities.publish(CapabilityStatus("notes", CapabilityState.READY, "Notas locais."))
            capabilities.publish(CapabilityStatus("tasks", CapabilityState.READY, "Tarefas locais."))
            capabilities.publish(CapabilityStatus("local_ai", CapabilityState.READY, "Modelo local."))
            notes, tasks = LocalNoteExecutor(root / "notes"), LocalTaskExecutor(root / "tasks")
            notes(ActionProposal("notes", "create", {"content": "Comprar café."}, "Salvar nota"))
            tasks(ActionProposal("tasks", "create", {"title": "Moer café", "due_date": None}, "Criar tarefa"))
            class Client:
                context = ""

                def generate(self, _text, *, context=""):
                    self.context = context
                    return "Resposta local."

            client = Client()
            runtime = CoreRuntime(capabilities, responder=LocalAIResponder(DeterministicResponder(capabilities), client))
            runtime.process_turn("Lembrar do café")
            server = LocalApiServer(runtime, capabilities, notes=notes, tasks=tasks, memory=LocalMemoryIndex(root / "memory.sqlite3"))
            server.start()
            try:
                request = Request(
                    server.url + "/v1/memory/search?q=caf%C3%A9",
                    headers={"Authorization": f"Bearer {server.token}"},
                )
                with urlopen(request, timeout=2) as response:
                    body = json.loads(response.read())
                self.assertEqual({entry["source"] for entry in body["entries"]}, {"note", "task", "conversation"})
                selected = [next(entry["id"] for entry in body["entries"] if entry["source"] == "note")]
                status, proposal = self._request(server, "/v1/context-proposals", {"entry_ids": selected})
                self.assertEqual(status, 201)
                status, confirmed = self._request(server, f"/v1/context-proposals/{proposal['approval_id']}/confirm", {"token": proposal["token"]})
                self.assertEqual(status, 200)
                status, turn = self._request(server, "/v1/turns", {"text": "O que devo comprar?", "context_id": confirmed["context_id"]})
                self.assertEqual(status, 201)
                self.assertEqual(turn["response"]["kind"], "local_ai_context")
                self.assertIn("Comprar café", client.context)
                with self.assertRaises(HTTPError):
                    self._request(server, "/v1/turns", {"text": "Reutilizar", "context_id": confirmed["context_id"]})
            finally:
                server.stop()

    @staticmethod
    def _request(server, path, payload):
        request = Request(
            server.url + path,
            data=json.dumps(payload).encode(),
            method="POST",
            headers={"Authorization": f"Bearer {server.token}", "Content-Type": "application/json"},
        )
        with urlopen(request, timeout=2) as response:
            return response.status, json.loads(response.read())
