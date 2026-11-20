"""Undoing a deletion made by command recreates the note or plain task with a new identifier."""

from jarvis_core.receipts import EffectState
from regression_helpers import proposal
from test_undo import ZONE, UndoCase

NOTHING = "Não há ação recente"


class DeletionUndoTests(UndoCase):
    def create_task(self, **fields):
        receipt = self.tasks(proposal("tasks", "create", {"title": "Revisar relatório", **fields}))
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        return receipt.evidence["task_id"]

    def test_a_deleted_note_is_recreated_with_the_same_text_and_a_new_identifier(self):
        note_id = self.run_command("anote comprar café e pão").evidence["note_id"]
        text = self.notes.read(note_id)
        self.run_command("exclua nota " + note_id)
        self.assertEqual(self.notes.list(), ())
        outcome = self.undo()
        self.assertEqual(outcome["routing"], "proposal")
        self.assertEqual(
            (outcome["review"]["capability"], outcome["review"]["action"]), ("notes", "create")
        )
        self.assertIn("recriar a nota", outcome["review"]["data"]["undo"])
        self.assertIn("novo identificador", outcome["review"]["data"]["undo"])
        self.assertEqual(self.notes.list(), (), "a review changes nothing")
        receipt = self.apply(outcome)
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        restored = self.notes.list()
        self.assertEqual(len(restored), 1)
        self.assertNotEqual(restored[0]["id"], note_id)
        self.assertEqual(self.notes.read(restored[0]["id"]).strip(), text.strip())

    def test_a_deleted_plain_task_is_recreated_with_title_due_date_and_assignee(self):
        task_id = self.create_task(due_date="2030-03-04", assignee="Ana")
        self.run_command("exclua tarefa " + task_id)
        self.assertEqual(self.tasks.list(), ())
        outcome = self.undo()
        self.assertEqual(
            (outcome["review"]["capability"], outcome["review"]["action"]), ("tasks", "create")
        )
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        (restored,) = self.tasks.list()
        self.assertNotEqual(restored["id"], task_id)
        self.assertEqual(
            (
                restored["title"],
                restored["due_date"],
                restored["assignee"],
                restored["status"],
                restored["phase"],
            ),
            ("Revisar relatório", "2030-03-04", "Ana", "open", "active"),
        )

    def test_a_task_without_due_date_or_assignee_is_recreated_plainly(self):
        task_id = self.create_task()
        self.run_command("exclua tarefa " + task_id)
        self.assertEqual(self.apply(self.undo()).state, EffectState.CONFIRMED)
        (restored,) = self.tasks.list()
        self.assertEqual(
            (restored["title"], restored["due_date"], restored["assignee"]),
            ("Revisar relatório", "", ""),
        )

    def test_tasks_that_cannot_be_faithfully_recreated_are_not_offered(self):
        def prepared(setup):
            task_id = self.create_task()
            setup(task_id)
            return task_id

        cases = {
            "with steps": lambda t: self.tasks(
                proposal("tasks", "progress", {"task_id": t, "operation": "add", "title": "passo"})
            ),
            "paused": lambda t: self.tasks(
                proposal("tasks", "progress", {"task_id": t, "operation": "pause"})
            ),
            "completed": lambda t: self.tasks(proposal("tasks", "complete", {"task_id": t})),
        }
        for name, setup in cases.items():
            self.commands.discard_all()
            for item in self.tasks.list():
                self.tasks(proposal("tasks", "delete", {"task_id": item["id"]}))
            task_id = prepared(setup)
            self.run_command("exclua tarefa " + task_id)
            self.assertIn(NOTHING, self.undo()["message"], name)
            self.assertEqual(self.tasks.list(), (), name)

    def test_an_unrestorable_deletion_clears_older_entries_instead_of_skipping_over_it(self):
        self.run_command("anote antes")
        task_id = self.create_task()
        self.tasks(
            proposal(
                "tasks", "progress", {"task_id": task_id, "operation": "add", "title": "passo"}
            )
        )
        self.run_command("exclua tarefa " + task_id)
        self.assertIn(NOTHING, self.undo()["message"])
        self.assertEqual(len(self.notes.list()), 1, "the note creation is no longer offered")

    def test_restoring_is_a_normal_reviewed_step_in_the_stack_and_is_not_itself_undoable(self):
        first = self.run_command("anote primeira").evidence["note_id"]
        self.run_command("anote segunda")
        self.run_command("exclua nota " + first)
        listing = self.commands.prepare("o que posso desfazer", ZONE)["message"]
        self.assertIn("1. Recriar a nota que você acabou de excluir", listing)
        self.assertIn("2. Excluir a nota que você acabou de criar", listing)
        self.assertEqual(self.apply(self.undo()).state, EffectState.CONFIRMED)
        self.assertEqual(len(self.notes.list()), 2)
        # The next undo is the older creation, never the undo of the restoration.
        outcome = self.undo()
        self.assertEqual(
            (outcome["review"]["capability"], outcome["review"]["action"]), ("notes", "delete")
        )
        self.assertIn("segunda", outcome["review"]["data"]["content"])

    def test_the_content_is_kept_in_memory_only_and_expires_with_the_entry(self):
        note_id = self.run_command("anote efêmera").evidence["note_id"]
        self.run_command("exclua nota " + note_id)
        self.assertIn("content", self.commands._undo)
        self.commands.discard_all()
        self.assertIsNone(self.commands._undo)
        self.assertIn(NOTHING, self.undo()["message"])

    def test_a_failed_deletion_offers_nothing_new(self):
        note_id = self.run_command("anote fica").evidence["note_id"]
        outcome = self.commands.prepare("exclua nota " + note_id, ZONE)
        self.notes(
            proposal("notes", "delete", {"note_id": note_id})
        )  # gone before the confirmation
        receipt = self.apply(outcome)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertNotIn("recriar", self.commands.prepare("o que posso desfazer", ZONE)["message"])
