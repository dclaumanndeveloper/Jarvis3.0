from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from jarvis_core.tasks import LocalTaskExecutor
from jarvis_core.turns import ActionProposal
from jarvis_core.receipts import EffectState
from jarvis_core.backups import LocalBackupService


class TaskProgressTests(unittest.TestCase):
    def test_steps_survive_pause_cancel_restart_and_backup(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            tasks = LocalTaskExecutor(root / "tasks")
            create = ActionProposal("tasks", "create", {"title": "Estudar", "due_date": "2026-01-01"}, "Criar")
            tasks(create)
            def change(operation, **extra):
                return tasks(ActionProposal("tasks", "progress", {"task_id": create.id, "operation": operation, **extra}, "Revisar"))
            self.assertEqual(change("add", title="Ler capítulo").state, EffectState.CONFIRMED)
            self.assertEqual(tasks(ActionProposal("tasks", "complete", {"task_id": create.id}, "Concluir")).state, EffectState.FAILED)
            step = tasks.list()[0]["steps"][0]
            change("toggle", step_id=step["id"], done=True)
            change("pause")
            self.assertEqual(tasks.alerts(), ())
            self.assertEqual(change("add", title="Outra").state, EffectState.FAILED)
            change("cancel")
            self.assertEqual(tasks.summary()["completed"], 0)
            tasks = LocalTaskExecutor(root / "tasks")
            self.assertTrue(tasks.list()[0]["steps"][0]["done"])
            self.assertEqual(tasks.list()[0]["phase"], "cancelled")
            change("resume")
            backup = LocalBackupService(root).create(root / "saved.zip")
            change("toggle", step_id=step["id"], done=False)
            LocalBackupService(root).restore(backup)
            self.assertTrue(tasks.list()[0]["steps"][0]["done"])
            self.assertEqual(tasks(ActionProposal("tasks", "complete", {"task_id": create.id}, "Concluir")).state, EffectState.CONFIRMED)

    def test_progress_requires_approval_and_is_audited(self):
        from jarvis_core.runtime import CoreRuntime
        from jarvis_core.capabilities import CapabilityRegistry, CapabilityStatus, CapabilityState
        with TemporaryDirectory() as temp:
            tasks = LocalTaskExecutor(Path(temp) / "tasks")
            other = LocalTaskExecutor(Path(temp) / "other")
            create = ActionProposal("tasks", "create", {"title": "Estudar"}, "Criar")
            tasks(create)
            registry = CapabilityRegistry(["tasks"])
            registry.publish(CapabilityStatus("tasks", CapabilityState.READY))
            runtime = CoreRuntime(registry)
            runtime.register_executor("tasks", tasks)
            proposal = ActionProposal("tasks", "progress", {"task_id": create.id, "operation": "add", "title": "Ler"}, "Adicionar etapa")
            request = runtime.request_approval(runtime.receive("Etapa").id, proposal)
            self.assertEqual(tasks.list()[0]["steps"], [])
            self.assertEqual(other(proposal).state, EffectState.FAILED)
            runtime.confirm_and_execute(request)
            self.assertEqual(len(tasks.list()[0]["steps"]), 1)
            self.assertTrue(any(entry.state == "confirmed" for entry in runtime.recent_activity()))
