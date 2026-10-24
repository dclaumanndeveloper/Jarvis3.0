from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.receipts import EffectState
from jarvis_core.turns import ActionProposal


class LocalNoteExecutorTests(unittest.TestCase):
    def test_creates_a_new_local_note_with_verified_receipt(self):
        with TemporaryDirectory() as temporary:
            executor = LocalNoteExecutor(Path(temporary).resolve())
            proposal = ActionProposal("notes", "create", {"content": "comprar café"}, "Salvar nota.")

            receipt = executor(proposal)

            self.assertEqual(receipt.state, EffectState.CONFIRMED)
            self.assertEqual((Path(temporary) / f"{proposal.id}.txt").read_text(encoding="utf-8"), "comprar café\n")

    def test_rejects_a_non_note_proposal_without_writing(self):
        with TemporaryDirectory() as temporary:
            receipt = LocalNoteExecutor(Path(temporary).resolve())(
                ActionProposal("notes", "delete", {"content": "não"}, "Proposta inválida.")
            )

            self.assertEqual(receipt.state, EffectState.FAILED)
            self.assertTrue(receipt.evidence["execution_skipped"])
            self.assertFalse((Path(temporary) / "notes").exists())

    def test_lists_reads_and_deletes_only_generated_note_ids(self):
        with TemporaryDirectory() as temporary:
            executor = LocalNoteExecutor(Path(temporary).resolve())
            created = ActionProposal("notes", "create", {"content": "nota persistida"}, "Salvar nota.")
            executor(created)

            self.assertEqual(executor.list()[0]["preview"], "nota persistida")
            self.assertEqual(executor.read(created.id), "nota persistida")
            receipt = executor(ActionProposal("notes", "delete", {"note_id": created.id}, "Excluir nota."))

            self.assertEqual(receipt.state, EffectState.CONFIRMED)
            self.assertEqual(executor.list(), ())
            self.assertIsNone(executor.read("../fora"))

    def test_searches_note_content_locally(self):
        with TemporaryDirectory() as temporary:
            executor = LocalNoteExecutor(Path(temporary).resolve())
            executor(ActionProposal("notes", "create", {"content": "Comprar café"}, "Salvar."))
            self.assertEqual(len(executor.search("CAFÉ")), 1)
