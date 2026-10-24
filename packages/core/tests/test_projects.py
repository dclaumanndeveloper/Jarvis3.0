from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.projects import ProjectCatalog


class ProjectCatalogTests(unittest.TestCase):
    def test_initialization_copies_legacy_data_into_personal_without_removing_it(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            (root / "notes").mkdir()
            (root / "notes" / "legacy.txt").write_text("preservar", encoding="utf-8")

            catalog = ProjectCatalog(root)

            self.assertEqual(catalog.active().name, "Pessoal")
            self.assertEqual((root / "notes" / "legacy.txt").read_text(encoding="utf-8"), "preservar")
            self.assertEqual((catalog.workspace() / "notes" / "legacy.txt").read_text(encoding="utf-8"), "preservar")

    def test_creates_isolated_project_workspace(self):
        with TemporaryDirectory() as temporary:
            catalog = ProjectCatalog(Path(temporary).resolve())
            project = catalog.create("Trabalho")

            self.assertEqual(project.name, "Trabalho")
            self.assertTrue(catalog.workspace(project.id).is_dir())
            self.assertEqual(len(catalog.list()), 2)
