from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from jarvis_core.backups import LocalBackupService
class BackupTests(unittest.TestCase):
 def test_creates_previewable_backup(self):
  with TemporaryDirectory() as temp:
   root=Path(temp).resolve(); (root/"notes").mkdir(); (root/"notes"/"a.txt").write_text("oi"); (root/"tasks").mkdir(); (root/"tasks"/"a.json").write_text("{}"); (root/"memory.sqlite3").write_bytes(b"memory")
   service=LocalBackupService(root); backup=service.create(root.parent/"backup.zip"); preview=service.preview(backup)
   self.assertIn("notes/a.txt", preview["files"]); self.assertIn("tasks/a.json", preview["files"])
   self.assertIn("memory.sqlite3", preview["files"])

 def test_restore_replaces_data_and_keeps_safety_copy(self):
  with TemporaryDirectory() as temp:
   root=Path(temp).resolve(); (root/"notes").mkdir(); (root/"notes"/"a.txt").write_text("antes")
   service=LocalBackupService(root); backup=service.create(root.parent/"restore.zip"); (root/"notes"/"a.txt").write_text("depois")
   safety=service.restore(backup)
   self.assertEqual((root/"notes"/"a.txt").read_text(),"antes"); self.assertTrue(safety.exists())
