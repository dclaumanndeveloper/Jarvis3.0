from types import SimpleNamespace
from unittest.mock import patch

from regression_helpers import OfflineCase, proposal
from jarvis_core.memory import LocalMemoryIndex, MemoryError
from jarvis_core.memory_maintenance import MemoryMaintenance
from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.receipts import EffectState
from jarvis_core.tasks import LocalTaskExecutor


class MemoryMaintenanceRegressionTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.notes = LocalNoteExecutor(self.root / "notes")
        self.tasks = LocalTaskExecutor(self.root / "tasks")
        self.memory = LocalMemoryIndex(self.root / "memory.sqlite3")
        self.maintenance = MemoryMaintenance(
            self.memory,
            self.notes,
            self.tasks,
            SimpleNamespace(recent_messages=lambda limit: ()),
            self.root,
        )

    def add_note(self, text):
        p = proposal("notes", "create", {"content": text})
        self.assertEqual(self.notes(p).state, EffectState.CONFIRMED)
        return "note:" + p.id

    def test_rollback_freezes_index_without_restoring_or_deleting_originals(self):
        old = self.add_note("Antiga")
        self.memory.refresh(self.notes, self.tasks, ())
        new = self.add_note("Nova")
        self.assertEqual(
            self.maintenance(proposal("memory", "reindex")).state, EffectState.CONFIRMED
        )
        self.assertTrue(self.memory.entries([new]))
        self.assertEqual(
            self.maintenance(proposal("memory", "rollback")).state, EffectState.CONFIRMED
        )
        self.memory.refresh(self.notes, self.tasks, ())
        self.assertTrue(self.memory.snapshot_frozen())
        self.assertTrue(self.memory.entries([old]))
        self.assertEqual(self.memory.entries([new]), ())
        self.assertEqual(len(self.notes.list()), 2)

    def test_failed_reindex_restores_prior_exclusions_and_retention(self):
        identifier = self.add_note("Reservada")
        self.memory.refresh(self.notes, self.tasks, ())
        self.memory.exclude(identifier)
        self.memory.set_conversation_retention(25)
        with patch.object(self.memory, "refresh", side_effect=MemoryError("Falha simulada")):
            self.assertEqual(
                self.maintenance(proposal("memory", "reindex")).state, EffectState.FAILED
            )
        self.assertEqual(self.memory.conversation_retention(), 25)
        self.assertIn(identifier, self.memory.excluded())
        self.assertEqual(self.memory.entries([identifier]), ())
