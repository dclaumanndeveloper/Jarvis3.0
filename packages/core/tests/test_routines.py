from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from jarvis_core.routines import LocalRoutineExecutor
from jarvis_core.receipts import EffectState
from jarvis_core.turns import ActionProposal
from jarvis_core.tasks import LocalTaskExecutor
from datetime import date
class RoutineTests(unittest.TestCase):
 def test_rejects_equivalent_routines_after_restart(self):
  with TemporaryDirectory() as temp:
   root = Path(temp).resolve()
   first = ActionProposal("routines", "create", {"title": "Revisar agenda", "frequency": "weekly"}, "Criar")
   self.assertEqual(LocalRoutineExecutor(root)(first).state, EffectState.CONFIRMED)
   duplicate = ActionProposal("routines", "create", {"title": " REVISAR   agenda ", "frequency": "weekly"}, "Criar")
   self.assertEqual(LocalRoutineExecutor(root)(duplicate).state, EffectState.FAILED)
   self.assertEqual(len(LocalRoutineExecutor(root).list()), 1)
 def test_occurrence_survives_restart_and_does_not_duplicate(self):
  with TemporaryDirectory() as temp:
   root = Path(temp).resolve()
   routines = LocalRoutineExecutor(root / "routines")
   proposal = ActionProposal("routines", "create", {"title": "Revisar", "frequency": "weekly"}, "Criar")
   routines(proposal)
   first = routines.occurrence(proposal.id, today=date(2026, 10, 20))
   second = routines.occurrence(proposal.id, today=date(2026, 10, 21))
   self.assertEqual(first["occurrence_id"], second["occurrence_id"])
   self.assertNotEqual(first["occurrence_id"], routines.occurrence(proposal.id, today=date(2026, 10, 27))["occurrence_id"])
   tasks = LocalTaskExecutor(root / "tasks")
   self.assertEqual(tasks(ActionProposal("tasks", "create", first, "Criar")).state, EffectState.CONFIRMED)
   restarted = LocalTaskExecutor(root / "tasks")
   self.assertEqual(restarted(ActionProposal("tasks", "create", second, "Criar")).state, EffectState.FAILED)
   self.assertEqual(len(restarted.list()), 1)
   self.assertEqual(restarted.alerts(today=date(2026, 10, 21))[0]["kind"], "overdue")
 def test_creates_lists_and_deletes_routine(self):
  with TemporaryDirectory() as temp:
   service=LocalRoutineExecutor(Path(temp).resolve()); proposal=ActionProposal("routines","create",{"title":"Revisar agenda","frequency":"weekly"},"Criar.")
   self.assertEqual(service(proposal).state,EffectState.CONFIRMED); self.assertEqual(service.list()[0]["frequency"],"weekly")
   self.assertEqual(service(ActionProposal("routines","delete",{"routine_id":proposal.id},"Excluir.")).state,EffectState.CONFIRMED); self.assertEqual(service.list(),())
