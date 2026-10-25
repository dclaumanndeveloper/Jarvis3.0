from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from jarvis_core.project_notebook import ProjectNotebook
from jarvis_core.tasks import LocalTaskExecutor
from jarvis_core.turns import ActionProposal
from jarvis_core.receipts import EffectState
from jarvis_core.backups import LocalBackupService
from jarvis_core.runtime import CoreRuntime
from jarvis_core.capabilities import CapabilityRegistry, CapabilityStatus, CapabilityState


class ProjectNotebookTests(unittest.TestCase):
    def test_confirmed_notebook_survives_restart_backup_and_isolation(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "one"
            notebook = ProjectNotebook(workspace)
            registry = CapabilityRegistry(["projects"])
            registry.publish(CapabilityStatus("projects", CapabilityState.READY))
            runtime = CoreRuntime(registry)
            runtime.register_executor("projects", notebook)
            values = {key: "Texto " + key for key in notebook.FIELDS}
            proposal = ActionProposal("projects", "update", values, "Salvar caderno")
            request = runtime.request_approval(runtime.receive("Atualizar projeto").id, proposal)
            self.assertEqual(notebook.read()["objective"], "")
            self.assertEqual(runtime.confirm_and_execute(request).state, EffectState.CONFIRMED)
            notebook(ActionProposal("projects", "decision", {"text": "Usar modelo local"}, "Registrar decisão"))
            service = LocalBackupService(workspace)
            backup = service.create(root / "backup.zip")
            notebook(ActionProposal("projects", "update", dict.fromkeys(notebook.FIELDS, "Alterado"), "Alterar"))
            service.restore(backup)
            restored = ProjectNotebook(workspace).read()
            self.assertEqual(restored["objective"], values["objective"])
            self.assertEqual(restored["decisions"][0]["text"], "Usar modelo local")
            self.assertEqual(ProjectNotebook(root / "two").read()["decisions"], [])
            self.assertTrue(any(entry.state == "confirmed" for entry in runtime.recent_activity()))

    def test_invalid_fields_do_not_change_notebook(self):
        with TemporaryDirectory() as temp:
            notebook = ProjectNotebook(Path(temp))
            self.assertEqual(notebook(ActionProposal("projects", "update", {"objective": 123}, "Salvar")).state, EffectState.FAILED)
            self.assertFalse(notebook.path.exists())

    def test_assignee_survives_task_updates_and_restart(self):
        with TemporaryDirectory() as temp:
            tasks = LocalTaskExecutor(Path(temp))
            create = ActionProposal("tasks", "create", {"title": "Revisar"}, "Criar")
            tasks(create)
            tasks(ActionProposal("tasks", "progress", {"task_id": create.id, "operation": "assign", "assignee": "Ana"}, "Atribuir"))
            tasks(ActionProposal("tasks", "update", {"task_id": create.id, "title": "Revisar hoje"}, "Alterar"))
            self.assertEqual(LocalTaskExecutor(Path(temp)).list()[0]["assignee"], "Ana")
