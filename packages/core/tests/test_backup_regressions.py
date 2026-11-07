import json
import zipfile

from regression_helpers import OfflineCase
from jarvis_core.backups import BackupError, LocalBackupService


class BackupRegressionTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.workspace = self.root / "project"
        self.workspace.mkdir()
        self.backups = LocalBackupService(self.workspace)

    def test_new_stores_roundtrip_without_touching_another_project(self):
        files = {
            "plans.json": b"plans",
            "productivity.json": b"focus",
            "health.sqlite3": b"health",
            "semantic.sqlite3": b"vectors",
        }
        for name, value in files.items():
            (self.workspace / name).write_bytes(value)
        other = self.root / "other"
        other.mkdir()
        (other / "plans.json").write_bytes(b"other project")
        archive = self.backups.create(self.root / "backup.zip")
        for name in files:
            (self.workspace / name).write_bytes(b"changed")
        safety = self.backups.restore(archive)
        for name, value in files.items():
            self.assertEqual((self.workspace / name).read_bytes(), value)
        self.assertEqual((other / "plans.json").read_bytes(), b"other project")
        with zipfile.ZipFile(safety) as saved:
            self.assertEqual(saved.read("plans.json"), b"changed")

    def test_traversal_is_rejected_before_any_original_changes(self):
        original = self.workspace / "plans.json"
        original.write_bytes(b"original")
        archive = self.root / "malicious.zip"
        with zipfile.ZipFile(archive, "w") as saved:
            saved.writestr("manifest.json", json.dumps({"format": "jarvis3-backup", "version": 1}))
            saved.writestr("notes/../../outside.txt", "attack")
        with self.assertRaises(BackupError):
            self.backups.restore(archive)
        self.assertEqual(original.read_bytes(), b"original")
        self.assertFalse((self.root / "outside.txt").exists())

    def test_symlinked_database_is_not_exported_from_another_project(self):
        outside = self.root / "private.sqlite3"
        outside.write_bytes(b"do not export")
        try:
            (self.workspace / "health.sqlite3").symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("Symlinks unavailable on this runner")
        with self.assertRaises(BackupError):
            self.backups.create(self.root / "backup.zip")
        self.assertEqual(outside.read_bytes(), b"do not export")

    def test_backup_destination_must_not_overwrite_a_symlink_target(self):
        outside = self.root / "outside.zip"
        outside.write_bytes(b"preserve")
        link = self.root / "backup.zip"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("Symlinks unavailable on this runner")
        with self.assertRaises(BackupError):
            self.backups.create(link)
        self.assertEqual(outside.read_bytes(), b"preserve")

    def test_invalid_manifest_is_reported_as_invalid_backup(self):
        archive = self.root / "invalid.zip"
        with zipfile.ZipFile(archive, "w") as saved:
            saved.writestr("manifest.json", "[]")
        with self.assertRaises(BackupError):
            self.backups.preview(archive)
