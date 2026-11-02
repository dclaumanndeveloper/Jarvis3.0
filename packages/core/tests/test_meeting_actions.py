import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from jarvis_core.meetings import Meetings
from jarvis_core.tasks import LocalTaskExecutor
from jarvis_core.project_notebook import ProjectNotebook
from jarvis_core.turns import ActionProposal
from jarvis_core.receipts import EffectState
from jarvis_core.runtime import CoreRuntime
from jarvis_core.capabilities import CapabilityRegistry, CapabilityStatus, CapabilityState
from jarvis_core.local_api import LocalApiServer
from jarvis_core.ollama import OllamaClient
from jarvis_core.backups import LocalBackupService
from urllib.request import Request, urlopen


class MeetingActionTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ai = SimpleNamespace(value={"enabled": True, "url": "http://127.0.0.1:11434", "model": "test"})
        self.service = Meetings(self.root / "meetings", self.ai)
        save = ActionProposal("meetings", "save", {"title": "Revisão", "transcript": "Ana deve testar até 2026-11-10. Decidimos usar Rust. Falta definir orçamento."}, "Salvar")
        self.service(save)
        self.identifier = save.id

    def proposal(self, action, **parameters):
        return ActionProposal("meetings", action, {"meeting_id": self.identifier, **parameters}, "Revisar")

    def extract(self, rows=None):
        rows = rows if rows is not None else [
            {"kind": "task", "text": "Testar", "assignee": "Ana", "due_date": "2026-11-10", "evidence": "Ana deve testar até 2026-11-10."},
            {"kind": "decision", "text": "Usar Rust", "assignee": "", "due_date": "", "evidence": "Decidimos usar Rust."},
            {"kind": "question", "text": "Qual orçamento?", "assignee": "", "due_date": "", "evidence": "Falta definir orçamento."}]
        with patch("jarvis_core.meetings.OllamaClient.generate", return_value=json.dumps({"items": rows})):
            return self.service(self.proposal("suggest"))

    def test_extraction_and_each_action_require_approval(self):
        registry = CapabilityRegistry(["meetings"])
        registry.publish(CapabilityStatus("meetings", CapabilityState.READY))
        runtime = CoreRuntime(registry)
        runtime.register_executor("meetings", self.service)
        row = {"kind": "task", "text": "Testar", "assignee": "", "due_date": "", "evidence": "Ana deve testar"}
        request = runtime.request_approval(runtime.receive("Extrair").id, self.proposal("suggest"))
        with patch("jarvis_core.meetings.OllamaClient.generate", return_value=json.dumps({"items": [row]})) as generate:
            generate.assert_not_called()
            self.assertNotIn("suggestions", self.service.get(self.identifier))
            runtime.confirm_and_execute(request)
        suggestion = self.service.get(self.identifier)["suggestions"][0]
        request = runtime.request_approval(runtime.receive("Criar").id, self.proposal("apply", suggestion_id=suggestion["id"]))
        self.assertEqual(LocalTaskExecutor(self.root / "tasks").list(), ())
        runtime.confirm_and_execute(request)
        self.assertEqual(len(LocalTaskExecutor(self.root / "tasks").list()), 1)
        with self.assertRaises(ValueError): runtime.confirm_and_execute(request)

    def test_reviewed_task_and_decision_are_not_duplicated_after_restart_or_deletion(self):
        self.assertEqual(self.extract().state, EffectState.CONFIRMED)
        suggestions = self.service.get(self.identifier)["suggestions"]
        task = self.proposal("apply", suggestion_id=suggestions[0]["id"], text="Testar versão revisada", assignee="Diego", due_date="2026-11-12")
        decision = self.proposal("apply", suggestion_id=suggestions[1]["id"])
        self.service(task)
        self.service(decision)
        executor = LocalTaskExecutor(self.root / "tasks")
        item = executor.list()[0]
        self.assertEqual((item["title"], item["assignee"], item["due_date"]), ("Testar versão revisada", "Diego", "2026-11-12"))
        restarted = Meetings(self.service.directory, self.ai)
        restarted(task)
        restarted(decision)
        self.assertEqual(len(executor.list()), 1)
        self.assertEqual(len(ProjectNotebook(self.root).read()["decisions"]), 1)
        (self.root / "tasks" / f"{item['id']}.json").unlink()
        restarted(task)
        self.assertEqual(executor.list(), ())
        with patch("jarvis_core.meetings.OllamaClient.generate") as generate:
            restarted(self.proposal("suggest"))
            generate.assert_not_called()

    def test_invalid_outputs_preserve_meeting(self):
        path = self.service.directory / f"{self.identifier}.json"
        before = path.read_bytes()
        invalid = [None, {"kind": "shell", "text": "x"}, {"kind": "task", "text": "x", "assignee": "", "due_date": "", "evidence": "inventado"}, {"kind": "task", "text": "x", "assignee": "Inventado", "due_date": "", "evidence": "Ana deve testar"}]
        for row in invalid:
            self.assertEqual(self.extract([row]).state, EffectState.FAILED)
            self.assertEqual(path.read_bytes(), before)
        self.ai.value["enabled"] = False
        self.assertEqual(self.service(self.proposal("suggest")).state, EffectState.FAILED)

    def test_invalid_edits_questions_and_interruption_cannot_create_actions(self):
        self.extract()
        rows = self.service.get(self.identifier)["suggestions"]
        for parameters in ({"suggestion_id": "missing"}, {"suggestion_id": rows[2]["id"]}, {"suggestion_id": rows[0]["id"], "due_date": "tomorrow"}):
            self.assertEqual(self.service(self.proposal("apply", **parameters)).state, EffectState.FAILED)
        with patch("jarvis_core.meetings.LocalTaskExecutor.__call__", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError): self.service(self.proposal("apply", suggestion_id=rows[0]["id"]))
        restarted = Meetings(self.service.directory, self.ai)
        receipt = restarted(self.proposal("apply", suggestion_id=rows[0]["id"]))
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIn("interrompida", receipt.message)
        self.assertEqual(LocalTaskExecutor(self.root / "tasks").list(), ())
        self.assertEqual(Meetings(self.root / "other" / "meetings", self.ai).list(), [])

    def test_all_transcript_chunks_are_read(self):
        item = self.service.get(self.identifier)
        item["transcript"] = "A" * 6000 + "B" * 6000 + "Final"
        self.service.write(item)
        with patch("jarvis_core.meetings.OllamaClient.generate", return_value='{"items": []}') as generate:
            self.assertEqual(self.service(self.proposal("suggest")).state, EffectState.CONFIRMED)
            self.assertEqual([call.kwargs["context"] for call in generate.call_args_list], ["A" * 6000, "B" * 6000, "Final"])

    def test_http_proposal_does_not_execute_until_token_confirmation(self):
        self.extract()
        registry = CapabilityRegistry(["meetings"])
        registry.publish(CapabilityStatus("meetings", CapabilityState.READY))
        runtime = CoreRuntime(registry)
        runtime.register_executor("meetings", self.service)
        server = LocalApiServer(runtime, registry)
        server.start()
        self.addCleanup(server.stop)
        def post(path, payload):
            request = Request(server.url + path, data=json.dumps(payload).encode(), headers={"Authorization": f"Bearer {server.token}", "Content-Type": "application/json"})
            with urlopen(request, timeout=3) as response:
                return json.loads(response.read())
        suggestion = self.service.get(self.identifier)["suggestions"][0]
        proposal = post("/v1/meeting-proposals", {"action": "apply", "meeting_id": self.identifier, "suggestion_id": suggestion["id"], "text": "Revisado", "assignee": "Diego", "due_date": "2026-11-12"})
        self.assertIn("Diego", proposal["proposal"]["summary"])
        self.assertEqual(LocalTaskExecutor(self.root / "tasks").list(), ())
        receipt = post(f"/v1/note-proposals/{proposal['approval_id']}/confirm", {"token": proposal["token"]})
        self.assertEqual(receipt["state"], "confirmed")
        self.assertEqual(LocalTaskExecutor(self.root / "tasks").list()[0]["assignee"], "Diego")

    def test_json_mode_is_opt_in_and_has_a_larger_output_budget(self):
        client = OllamaClient("http://127.0.0.1:11434", "test")
        with patch.object(client, "_request", return_value={"response": '{"items": []}'}) as request:
            client.generate("Extrair", json_mode=True)
            self.assertEqual(request.call_args.args[1]["format"], "json")
            self.assertEqual(request.call_args.args[1]["options"]["num_predict"], 2048)
            client.generate("Conversa")
            self.assertNotIn("format", request.call_args.args[1])

    def test_follow_up_identity_survives_task_changes_restart_backup_and_deletion(self):
        self.extract()
        suggestion = self.service.get(self.identifier)["suggestions"][0]
        self.service(self.proposal("apply", suggestion_id=suggestion["id"]))
        executor = LocalTaskExecutor(self.root / "tasks")
        identifier = suggestion["id"]
        operations = [
            ActionProposal("tasks", "update", {"task_id": identifier, "title": "Renomeada", "due_date": "2026-12-01"}, "Revisar"),
            ActionProposal("tasks", "progress", {"task_id": identifier, "operation": "assign", "assignee": "Bruno"}, "Revisar"),
            ActionProposal("tasks", "progress", {"task_id": identifier, "operation": "pause"}, "Revisar"),
        ]
        for proposal in operations:
            self.assertEqual(executor(proposal).state, EffectState.CONFIRMED)
        task = executor.list()[0]
        self.assertEqual((task["id"], task["title"], task["due_date"], task["assignee"], task["phase"]), (identifier, "Renomeada", "2026-12-01", "Bruno", "paused"))
        archive = LocalBackupService(self.root).create(self.root.parent / f"{self.root.name}-follow-up.zip")
        self.addCleanup(archive.unlink, missing_ok=True)
        restored = self.root / "restored"
        LocalBackupService(restored).restore(archive)
        saved = Meetings(restored / "meetings", self.ai).get(self.identifier)
        current = LocalTaskExecutor(restored / "tasks")
        self.assertEqual(saved["suggestions"][0]["id"], current.list()[0]["id"])
        for operation in ("cancel", "resume"):
            self.assertEqual(current(ActionProposal("tasks", "progress", {"task_id": identifier, "operation": operation}, "Revisar")).state, EffectState.CONFIRMED)
        self.assertEqual(current(ActionProposal("tasks", "complete", {"task_id": identifier}, "Revisar")).state, EffectState.CONFIRMED)
        self.assertEqual(current.list()[0]["status"], "completed")
        current(ActionProposal("tasks", "delete", {"task_id": identifier}, "Revisar"))
        self.assertEqual(current.list(), ())
        self.assertTrue(Meetings(restored / "meetings", self.ai).get(self.identifier)["suggestions"][0]["applied"])
