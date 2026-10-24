from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from jarvis_core.routines import LocalRoutineExecutor
from jarvis_core.receipts import EffectState
from jarvis_core.turns import ActionProposal
class RoutineTests(unittest.TestCase):
 def test_creates_lists_and_deletes_routine(self):
  with TemporaryDirectory() as temp:
   service=LocalRoutineExecutor(Path(temp).resolve()); proposal=ActionProposal("routines","create",{"title":"Revisar agenda","frequency":"weekly"},"Criar.")
   self.assertEqual(service(proposal).state,EffectState.CONFIRMED); self.assertEqual(service.list()[0]["frequency"],"weekly")
   self.assertEqual(service(ActionProposal("routines","delete",{"routine_id":proposal.id},"Excluir.")).state,EffectState.CONFIRMED); self.assertEqual(service.list(),())
