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
            created = ActionProposal("tasks", "create", {"title": "Ler documentação"}, "Criar tarefa.")
            self.assertEqual(executor(created).state, EffectState.CONFIRMED)
            self.assertEqual(executor.list()[0]["status"], "open")

            completion = ActionProposal("tasks", "complete", {"task_id": created.id}, "Concluir tarefa.")
            self.assertEqual(executor(completion).state, EffectState.CONFIRMED)
            self.assertEqual(executor.list()[0]["status"], "completed")

    def test_rejects_path_like_task_identifier(self):
        with TemporaryDirectory() as temporary:
            receipt = LocalTaskExecutor(Path(temporary).resolve())(
                ActionProposal("tasks", "complete", {"task_id": "../outside"}, "Concluir tarefa.")
            )
            self.assertEqual(receipt.state, EffectState.FAILED)
