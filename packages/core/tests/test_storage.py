from pathlib import Path
from contextlib import closing
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.approvals import ApprovalError
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.receipts import EffectState, ExecutionReceipt
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore, StorageError
from jarvis_core.turns import ActionProposal, TurnStatus


class SQLiteRuntimeStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.path = (Path(self.temp.name) / "jarvis.sqlite3").resolve()
        self.registry = CapabilityRegistry(["demo"])
        self.registry.publish(CapabilityStatus("demo", CapabilityState.READY))
        self.proposal = ActionProposal("demo", "run", {}, "Executar demonstração.")

    def tearDown(self):
        self.temp.cleanup()

    def runtime(self):
        runtime = CoreRuntime(self.registry, store=SQLiteRuntimeStore(self.path))
        runtime.register_executor(
            "demo", lambda _: ExecutionReceipt(EffectState.CONFIRMED, "Executado.", {"state_verified": True})
        )
        return runtime

    def test_turn_and_receipt_survive_runtime_restart(self):
        first = self.runtime()
        turn = first.receive("execute")
        receipt = first.confirm_and_execute(first.request_approval(turn.id, self.proposal))

        restarted = self.runtime()

        self.assertEqual(restarted.turn(turn.id).status, TurnStatus.RESPONDED)
        stored = SQLiteRuntimeStore(self.path).receipts_for_turn(turn.id)
        self.assertEqual(stored, (receipt,))

    def test_restart_invalidates_pending_approval_without_persisting_token(self):
        first = self.runtime()
        turn = first.receive("execute")
        request = first.request_approval(turn.id, self.proposal)

        restarted = self.runtime()

        self.assertEqual(SQLiteRuntimeStore(self.path).approval_audit(request.approval_id).state, "invalidated")
        with self.assertRaises(ApprovalError):
            restarted.confirm_and_execute(request)

    def test_conversation_survives_runtime_restart(self):
        first = self.runtime()
        result = first.process_turn("ajuda")

        restarted = self.runtime()

        self.assertEqual(restarted.turn(result.turn.id).status, TurnStatus.RESPONDED)
        messages = restarted.recent_messages()
        self.assertEqual([message.content for message in messages[:1]], ["ajuda"])
        self.assertEqual(messages[-1].role, "assistant")

    def test_recent_activity_exposes_receipt_without_evidence_payload(self):
        runtime = self.runtime()
        turn = runtime.receive("execute")
        runtime.confirm_and_execute(runtime.request_approval(turn.id, self.proposal))
        entry = SQLiteRuntimeStore(self.path).recent_activity()[0]
        self.assertEqual(entry.kind, "receipt")
        self.assertEqual(entry.state, "confirmed")
        self.assertEqual(entry.message, "Executado.")

    def test_version_one_database_is_migrated_without_losing_turns(self):
        connection = sqlite3.connect(self.path)
        connection.executescript(
            """
            CREATE TABLE turns (id TEXT PRIMARY KEY, text TEXT NOT NULL, status TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE TABLE receipts (id TEXT PRIMARY KEY, turn_id TEXT NOT NULL, state TEXT NOT NULL, message TEXT NOT NULL, evidence_json TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE approval_audit (id TEXT PRIMARY KEY, turn_id TEXT NOT NULL, proposal_id TEXT NOT NULL, capability TEXT NOT NULL, action TEXT NOT NULL, state TEXT NOT NULL, updated_at TEXT NOT NULL);
            INSERT INTO turns VALUES ('legacy', 'texto antigo', 'received', '2026-01-01T00:00:00+00:00');
            PRAGMA user_version = 1;
            """
        )
        connection.close()

        migrated = SQLiteRuntimeStore(self.path)

        self.assertEqual(migrated.get_turn("legacy").text, "texto antigo")
        with closing(sqlite3.connect(self.path)) as verification:
            self.assertEqual(verification.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertIsNotNone(verification.execute("SELECT name FROM sqlite_master WHERE name='messages'").fetchone())

    def test_corrupted_database_is_rejected_without_repairing_it(self):
        self.path.write_text("not a sqlite database", encoding="utf-8")

        with self.assertRaises(StorageError):
            SQLiteRuntimeStore(self.path)

    def test_rejects_relative_database_path(self):
        with self.assertRaises(StorageError):
            SQLiteRuntimeStore(Path("jarvis.sqlite3"))
