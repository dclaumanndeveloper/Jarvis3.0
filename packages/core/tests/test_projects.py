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

    def test_can_activate_existing_project_without_changing_others(self):
        with TemporaryDirectory() as temporary:
            catalog = ProjectCatalog(Path(temporary).resolve())
            work = catalog.create("Trabalho")

            activated = catalog.activate(work.id)

            self.assertEqual(activated, work)
            self.assertEqual(catalog.active(), work)
            self.assertEqual(len(catalog.list()), 2)

    def test_rejects_activation_of_unknown_project(self):
        with TemporaryDirectory() as temporary:
            catalog = ProjectCatalog(Path(temporary).resolve())
            with self.assertRaisesRegex(ValueError, "não encontrado"):
                catalog.activate("p_missing")
