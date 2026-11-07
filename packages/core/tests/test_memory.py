from pathlib import Path
from contextlib import closing
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.conversation import ConversationMessage, ConversationRole
from jarvis_core.memory import LocalMemoryIndex
from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.receipts import EffectState, ExecutionReceipt
from jarvis_core.tasks import LocalTaskExecutor
from jarvis_core.turns import ActionProposal


class LocalMemoryIndexTests(unittest.TestCase):
    def test_upgrade_preserves_entries_retention_and_exclusions(self):
        import sqlite3
        proposal = ActionProposal("notes", "create", {"content": "Preservar"}, "Salvar")
        self.notes(proposal)
        self.index.refresh(self.notes, self.tasks, ())
        self.index.exclude(f"note:{proposal.id}")
        self.index.set_conversation_retention(25)
        with closing(sqlite3.connect(self.index.path)) as connection, connection:
            connection.execute("PRAGMA user_version = 2")
        upgraded = LocalMemoryIndex(self.index.path)
        self.assertEqual(upgraded.conversation_retention(), 25)
        self.assertIn(f"note:{proposal.id}", upgraded.excluded())

    def test_project_fields_are_separate_selectable_entries_and_remain_local(self):
        from jarvis_core.project_notebook import ProjectNotebook
        root = Path(self.temporary.name)
        notebook = ProjectNotebook(root)
        notebook(ActionProposal("projects", "update", {"objective": "Entregar projeto Atlas", "description": "Descrição reservada", "stopping_point": "Revisão", "next_step": "Testar"}, "Salvar"))
        notebook(ActionProposal("projects", "decision", {"text": "Projeto usa modelo local"}, "Decidir"))
        self.index.refresh(self.notes, self.tasks, (), notebook=notebook)
        results = self.index.search("projeto")
        self.assertTrue(any(entry.id == "project:objective" for entry in results))
        selected = self.index.entries(["project:objective"])
        self.assertEqual(len(selected), 1)
        self.assertNotIn("reservada", selected[0].excerpt)
        self.assertTrue(self.index.exclude("project:objective"))
        self.index.refresh(self.notes, self.tasks, (), notebook=notebook)
        self.assertEqual(self.index.entries(["project:objective"]), ())
        other = LocalMemoryIndex(root / "other" / "memory.sqlite3")
        other.refresh(self.notes, self.tasks, (), notebook=ProjectNotebook(root / "other"))
        self.assertEqual(other.search("Atlas"), ())

    def setUp(self):
        self.temporary = TemporaryDirectory()
        root = Path(self.temporary.name)
        self.notes = LocalNoteExecutor(root / "notes")
        self.tasks = LocalTaskExecutor(root / "tasks")
        self.index = LocalMemoryIndex(root / "memory.sqlite3")

    def tearDown(self):
        self.temporary.cleanup()

    def test_indexes_notes_tasks_and_conversations_without_network(self):
        note = ActionProposal("notes", "create", {"content": "Comprar café especial."}, "Salvar nota")
        task = ActionProposal("tasks", "create", {"title": "Comprar filtro", "due_date": None}, "Criar tarefa")
        self.assertEqual(self.notes(note).state, EffectState.CONFIRMED)
        self.assertEqual(self.tasks(task).state, EffectState.CONFIRMED)
        message = ConversationMessage("turn-1", ConversationRole.USER, "Lembrar do café")

        self.index.refresh(self.notes, self.tasks, (message,))

        results = self.index.search("café")
        self.assertEqual({entry.source for entry in results}, {"note", "conversation"})
        self.assertEqual(self.index.search("filtro")[0].source, "task")

    def test_refresh_removes_deleted_source_from_snapshot(self):
        proposal = ActionProposal("notes", "create", {"content": "Segredo temporário."}, "Salvar nota")
        self.notes(proposal)
        self.index.refresh(self.notes, self.tasks, ())
        self.assertEqual(len(self.index.search("segredo")), 1)

        self.notes(ActionProposal("notes", "delete", {"note_id": proposal.id}, "Excluir nota"))
        self.index.refresh(self.notes, self.tasks, ())

        self.assertEqual(self.index.search("segredo"), ())

    def test_resolves_only_existing_unique_entry_ids(self):
        proposal = ActionProposal("notes", "create", {"content": "Contexto aprovado."}, "Salvar nota")
        self.notes(proposal)
        self.index.refresh(self.notes, self.tasks, ())
        entry_id = self.index.search("contexto")[0].id

        self.assertEqual(self.index.entries([entry_id])[0].id, entry_id)
        self.assertEqual(self.index.entries([entry_id, entry_id]), ())
        self.assertEqual(self.index.entries(["note:inexistente"]), ())

    def test_exclusion_survives_refresh_and_can_be_restored(self):
        proposal = ActionProposal("notes", "create", {"content": "Não indexar novamente."}, "Salvar nota")
        self.notes(proposal)
        self.index.refresh(self.notes, self.tasks, ())
        entry_id = self.index.search("indexar")[0].id

        self.assertTrue(self.index.exclude(entry_id))
        self.index.refresh(self.notes, self.tasks, ())
        self.assertEqual(self.index.search("indexar"), ())
        self.assertTrue(self.index.include(entry_id))
        self.index.refresh(self.notes, self.tasks, ())
        self.assertEqual(self.index.search("indexar")[0].id, entry_id)

    def test_conversation_retention_zero_keeps_original_messages_out_of_index(self):
        message = ConversationMessage("turn-1", ConversationRole.USER, "Memória temporária")
        self.index.set_conversation_retention(0)
        self.index.refresh(self.notes, self.tasks, (message,))
        self.assertEqual(self.index.search("temporária"), ())
