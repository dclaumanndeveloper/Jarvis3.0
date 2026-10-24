from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.receipts import EffectState
from jarvis_core.tasks import LocalTaskExecutor
from jarvis_core.turns import ActionProposal


class LocalTaskExecutorTests(unittest.TestCase):
    def test_creates_and_completes_a_task(self):
        with TemporaryDirectory() as temporary:
            executor = LocalTaskExecutor(Path(temporary).resolve())
            created = ActionProposal("tasks", "create", {"title": "Ler documentação", "due_date": "2026-12-31"}, "Criar tarefa.")
            self.assertEqual(executor(created).state, EffectState.CONFIRMED)
            self.assertEqual(executor.list()[0]["status"], "open")
            self.assertEqual(executor.list()[0]["due_date"], "2026-12-31")

            completion = ActionProposal("tasks", "complete", {"task_id": created.id}, "Concluir tarefa.")
            self.assertEqual(executor(completion).state, EffectState.CONFIRMED)
            self.assertEqual(executor.list()[0]["status"], "completed")

    def test_rejects_path_like_task_identifier(self):
        with TemporaryDirectory() as temporary:
            receipt = LocalTaskExecutor(Path(temporary).resolve())(
                ActionProposal("tasks", "complete", {"task_id": "../outside"}, "Concluir tarefa.")
            )
            self.assertEqual(receipt.state, EffectState.FAILED)

    def test_rejects_invalid_due_date_without_writing(self):
        with TemporaryDirectory() as temporary:
            executor = LocalTaskExecutor(Path(temporary).resolve())
            receipt = executor(ActionProposal("tasks", "create", {"title": "Data", "due_date": "amanhã"}, "Criar tarefa."))
            self.assertEqual(receipt.state, EffectState.FAILED)
            self.assertEqual(executor.list(), ())

    def test_updates_and_deletes_a_task(self):
        with TemporaryDirectory() as temporary:
            executor = LocalTaskExecutor(Path(temporary).resolve())
            created = ActionProposal("tasks", "create", {"title": "Antiga"}, "Criar.")
            executor(created)
            self.assertEqual(executor(ActionProposal("tasks", "update", {"task_id": created.id, "title": "Nova", "due_date": "2027-01-01"}, "Editar.")).state, EffectState.CONFIRMED)
            self.assertEqual(executor.list()[0]["title"], "Nova")
            self.assertEqual(executor(ActionProposal("tasks", "delete", {"task_id": created.id}, "Excluir.")).state, EffectState.CONFIRMED)
            self.assertEqual(executor.list(), ())
