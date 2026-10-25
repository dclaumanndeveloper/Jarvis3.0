from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import sys
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from jarvis_core.routines import LocalRoutineExecutor
from jarvis_core.tasks import LocalTaskExecutor
from jarvis_core.turns import ActionProposal

class ScheduleTests(unittest.TestCase):
    def test_successful_generation_is_audited_in_persistent_runtime(self):
        from jarvis_core.runtime import CoreRuntime
        from jarvis_core.storage import SQLiteRuntimeStore
        from jarvis_core.capabilities import CapabilityRegistry
        with TemporaryDirectory() as temp:
            root = Path(temp)
            routines = LocalRoutineExecutor(root / "routines")
            tasks = LocalTaskExecutor(root / "tasks")
            runtime = CoreRuntime(CapabilityRegistry([]), store=SQLiteRuntimeStore(root / "runtime.sqlite3"))
            create = ActionProposal("routines", "create", {"title": "Revisar", "frequency": "weekly"}, "Criar")
            routines(create)
            routines(ActionProposal("routines", "schedule", {"routine_id": create.id, "start_date": "2026-01-01", "enabled": True}, "Autorizar"))
            routines.tick(tasks, today=date(2026, 1, 1), audit=runtime.record_scheduled_effect)
            restored = CoreRuntime(CapabilityRegistry([]), store=SQLiteRuntimeStore(root / "runtime.sqlite3"))
            self.assertTrue(any(entry.state == "confirmed" and entry.message == "Tarefa local criada." for entry in restored.recent_activity()))

    def test_audit_failure_state_and_project_isolation(self):
        from jarvis_core.receipts import EffectState, ExecutionReceipt
        with TemporaryDirectory() as temp:
            root = Path(temp)
            routines = LocalRoutineExecutor(root / "one" / "routines")
            other = LocalRoutineExecutor(root / "two" / "routines")
            create = ActionProposal("routines", "create", {"title": "Revisar", "frequency": "weekly"}, "Criar")
            routines(create)
            routines(ActionProposal("routines", "schedule", {"routine_id": create.id, "start_date": "2026-01-01", "enabled": True}, "Autorizar"))
            self.assertEqual(routines.schedules(today=date(2026, 1, 2))[0]["state"], "overdue")
            events = []
            routines.tick(lambda _: ExecutionReceipt(EffectState.FAILED, "Sem espaço", {"execution_skipped": True}), today=date(2026, 1, 1), audit=lambda text, receipt: events.append((text, receipt)))
            self.assertEqual(len(events), 1)
            self.assertEqual(routines.schedules()[0]["state"], "failed")
            self.assertFalse(routines.schedules()[0]["enabled"])
            self.assertEqual(other.schedules(), [])
            routines.tick(lambda _: self.fail("Falha pausada executou novamente"), today=date(2026, 1, 1))

    def test_restore_preserves_schedule_and_occurrence_reservation(self):
        from jarvis_core.backups import LocalBackupService
        with TemporaryDirectory() as temp:
            root = Path(temp)
            routines = LocalRoutineExecutor(root / "routines")
            tasks = LocalTaskExecutor(root / "tasks")
            create = ActionProposal("routines", "create", {"title": "Revisar", "frequency": "weekly"}, "Criar")
            routines(create)
            routines(ActionProposal("routines", "schedule", {"routine_id": create.id, "start_date": "2026-01-01", "enabled": True}, "Autorizar"))
            routines.tick(tasks, today=date(2026, 1, 1))
            service = LocalBackupService(root)
            backup = service.create(root / "snapshot.zip")
            routines.tick(tasks, today=date(2026, 1, 8))
            service.restore(backup)
            restored = LocalRoutineExecutor(root / "routines")
            restored.tick(tasks, today=date(2026, 1, 1))
            self.assertEqual(len(tasks.list()), 1)
            self.assertEqual(restored.schedules()[0]["next_date"], "2026-01-08")

    def test_authorization_restart_and_month_end(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            routines = LocalRoutineExecutor(root / "routines")
            tasks = LocalTaskExecutor(root / "tasks")
            create = ActionProposal("routines", "create", {"title": "Revisar", "frequency": "monthly"}, "Criar")
            routines(create)
            routines.tick(tasks, today=date(2026, 1, 31))
            self.assertEqual(tasks.list(), ())
            routines(ActionProposal("routines", "schedule", {"routine_id": create.id, "start_date": "2026-01-31", "enabled": True}, "Autorizar"))
            routines.tick(tasks, today=date(2026, 1, 31))
            restarted = LocalRoutineExecutor(root / "routines")
            restarted.tick(tasks, today=date(2026, 1, 31))
            self.assertEqual(len(tasks.list()), 1)
            self.assertEqual(restarted.schedules()[0]["next_date"], "2026-02-28")
            restarted.tick(tasks, today=date(2026, 2, 28))
            self.assertEqual(restarted.schedules()[0]["next_date"], "2026-03-31")

    def test_paused_and_missed_dates_do_not_generate(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            routines = LocalRoutineExecutor(root / "routines")
            tasks = LocalTaskExecutor(root / "tasks")
            create = ActionProposal("routines", "create", {"title": "Revisar", "frequency": "weekly"}, "Criar")
            routines(create)
            for enabled in (False, True):
                routines(ActionProposal("routines", "schedule", {"routine_id": create.id, "start_date": "2026-01-01", "enabled": enabled}, "Revisar"))
                routines.tick(tasks, today=date(2026, 1, 2))
                self.assertEqual(tasks.list(), ())
