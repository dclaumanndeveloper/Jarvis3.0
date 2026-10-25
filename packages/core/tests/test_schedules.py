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
