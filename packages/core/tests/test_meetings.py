from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import sys
import unittest
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from jarvis_core.meetings import Meetings
from jarvis_core.runtime import CoreRuntime
from jarvis_core.capabilities import CapabilityRegistry, CapabilityStatus, CapabilityState
from jarvis_core.turns import ActionProposal
from jarvis_core.receipts import EffectState
from jarvis_core.backups import LocalBackupService


class MeetingTests(unittest.TestCase):
    def test_long_transcript_uses_all_chunks_and_resumes_summaries(self):
        with TemporaryDirectory() as temp:
            service = Meetings(Path(temp), None)
            item = {"id": "a" * 32, "transcript": "A" * 6000 + "B" * 6000 + "C" * 20}
            calls = []
            class Client:
                fail = True
                def generate(self, prompt, *, context):
                    calls.append(context)
                    if context.startswith("B") and self.fail:
                        raise OllamaError("interrompido")
                    return "Resumo " + context[0]
            from jarvis_core.ollama import OllamaError
            client = Client()
            with self.assertRaises(OllamaError): service.draft(client, item, {"model": "test"})
            client.fail = False
            self.assertTrue(service.draft(client, item, {"model": "test"}))
            self.assertEqual(sum(context == "A" * 6000 for context in calls), 1)
            self.assertIn("C" * 20, calls)
            self.assertIn("Resumo A", calls[-1])
            self.assertIn("Resumo C", calls[-1])

    def test_ollama_failure_preserves_saved_meeting_and_reports_clear_error(self):
        from jarvis_core.ollama import OllamaError
        with TemporaryDirectory() as temp:
            ai = SimpleNamespace(value={"enabled": True, "url": "http://127.0.0.1:11434", "model": "test"})
            service = Meetings(Path(temp) / "meetings", ai)
            save = ActionProposal("meetings", "save", {"title": "Teste", "transcript": "Transcrição revisada"}, "Salvar")
            service(save)
            path = service.directory / f"{save.id}.json"
            before = path.read_bytes()
            with patch("jarvis_core.meetings.OllamaClient.generate", side_effect=OllamaError("Timeout")):
                receipt = service(ActionProposal("meetings", "draft", {"meeting_id": save.id}, "Gerar ata"))
            self.assertEqual(receipt.state, EffectState.FAILED)
            self.assertIn("Ollama", receipt.message)
            self.assertEqual(path.read_bytes(), before)

    def test_meeting_save_and_draft_require_separate_approval(self):
        with TemporaryDirectory() as temp:
            ai = SimpleNamespace(value={"enabled": True, "url": "http://127.0.0.1:11434", "model": "test"})
            service = Meetings(Path(temp) / "meetings", ai)
            registry = CapabilityRegistry(["meetings"])
            registry.publish(CapabilityStatus("meetings", CapabilityState.READY))
            runtime = CoreRuntime(registry)
            runtime.register_executor("meetings", service)
            save = ActionProposal("meetings", "save", {"title": "Revisão", "transcript": "Decidimos testar o projeto."}, "Salvar")
            with patch("jarvis_core.meetings.OllamaClient.generate", return_value="Rascunho revisável") as generate:
                request = runtime.request_approval(runtime.receive("Salvar").id, save)
                self.assertEqual(service.list(), [])
                runtime.confirm_and_execute(request)
                generate.assert_not_called()
                draft = runtime.request_approval(runtime.receive("Ata").id, ActionProposal("meetings", "draft", {"meeting_id": save.id}, "Gerar ata"))
                generate.assert_not_called()
                runtime.confirm_and_execute(draft)
                self.assertEqual(generate.call_args.kwargs["context"], "Decidimos testar o projeto.")
                self.assertEqual(service.get(save.id)["draft"], "Rascunho revisável")
                with self.assertRaises(ValueError): runtime.confirm_and_execute(draft)
            self.assertTrue(any(item.state == "confirmed" for item in runtime.recent_activity()))

    def test_backup_restart_isolation_and_disabled_ai(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            ai = SimpleNamespace(value={"enabled": False})
            service = Meetings(root / "project" / "meetings", ai)
            save = ActionProposal("meetings", "save", {"title": "Revisão", "transcript": "Texto revisado"}, "Salvar")
            service(save)
            self.assertEqual(service(ActionProposal("meetings", "draft", {"meeting_id": save.id}, "Ata")).state, EffectState.FAILED)
            backup = LocalBackupService(root / "project")
            archive = backup.create(root / "backup.zip")
            (service.directory / f"{save.id}.json").unlink()
            backup.restore(archive)
            self.assertEqual(Meetings(service.directory, ai).get(save.id)["transcript"], "Texto revisado")
            self.assertEqual(Meetings(root / "other" / "meetings", ai).list(), [])

    def test_oversized_transcript_is_rejected(self):
        with TemporaryDirectory() as temp:
            service = Meetings(Path(temp), None)
            result = service(ActionProposal("meetings", "save", {"title": "Reunião", "transcript": "x" * 120001}, "Salvar"))
            self.assertEqual(result.state, EffectState.FAILED)
