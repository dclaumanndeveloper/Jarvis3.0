import json
import os
import zipfile
from datetime import datetime
from zoneinfo import ZoneInfo

from jarvis_core.agenda import LocalAgenda
from jarvis_core.backups import BackupError, LocalBackupService
from jarvis_core.legacy_import import LegacyImport, read_source
from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.productivity import ProductivityHub
from jarvis_core.receipts import EffectState
from jarvis_core.tasks import LocalTaskExecutor
from jarvis_core.turns import ActionProposal
from jarvis_core.workouts import Workouts
from legacy_samples import NOW, legacy_backup, legacy_folder, legacy_profile, tree_digest
from regression_helpers import OfflineCase


class LegacyImportTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.workspace = self.root / "projeto"
        self.workspace.mkdir()
        self.service = self.make(self.workspace)
        self.source = legacy_folder(self.root / "Jarvis2.0")

    def make(self, workspace):
        self.notes = LocalNoteExecutor(workspace / "notes")
        self.agenda = LocalAgenda(
            workspace, ProductivityHub(workspace, LocalTaskExecutor(workspace / "tasks"))
        )
        self.workouts = Workouts(workspace)
        return LegacyImport(
            workspace,
            notes=self.notes,
            agenda=self.agenda,
            workouts=self.workouts,
            now=lambda: NOW,
        )

    def confirm(self, review, service=None):
        service = service or self.service
        parameters = {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}
        return service(
            ActionProposal("legacy_import", service.action(parameters), parameters, "Importar")
        )

    def contents(self):
        return [self.notes.read(item["id"]) for item in self.notes.list()]

    def test_folder_preview_counts_and_lists_what_is_not_imported(self):
        preview = self.service.prepare("import", {"path": str(self.source)})["preview"]
        self.assertEqual(preview["kind"], "pasta")
        self.assertEqual(
            preview["counts"],
            {"facts": 2, "projects": 1, "meetings": 1, "agenda": 2, "workouts": 2, "notes": 3},
        )
        skipped = {item["reason"]: item["count"] for item in preview["skipped"]}
        self.assertEqual(
            skipped,
            {
                "concluídos, cancelados ou perdidos no 2.0": 1,
                "data única já passou": 1,
                "mensagem acima de 200 caracteres": 1,
            },
        )
        groups = {item["what"] for item in preview["not_imported"]}
        for label in (
            "Tempo de tela",
            "Memória em formato pickle",
            "Histórico de conversas",
            "Vetores e índices de embeddings",
            "Perfis de voz",
            "Planos, fluxos, agendamentos e rotinas por evento",
            "Estado de cognição, aprendizado e telemetria",
        ):
            self.assertIn(label, groups)
        self.assertFalse((self.workspace / "notes").exists())  # a preview writes nothing

    def test_only_the_five_formats_are_read_and_never_the_pickle(self):
        kind, present, data, _ = read_source(str(self.source))
        self.assertEqual(kind, "pasta")
        self.assertIn("memory_db/facts.pkl", present)
        self.assertEqual(
            set(data),
            {
                "memory_db/facts.json",
                "projects.json",
                "meetings.json",
                "agenda.json",
                "workouts.json",
            },  # noqa: E501
        )

    def test_roundtrip_imports_once_and_never_changes_the_source(self):
        before = tree_digest(self.source)
        receipt = self.confirm(self.service.prepare("import", {"path": str(self.source)}))
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        self.assertEqual(tree_digest(self.source), before)
        notes = "\n".join(self.contents())
        self.assertIn("[preferências] Prefere café sem açúcar 0", notes)
        self.assertIn("[trabalho] Trabalha com bancos de dados 0", notes)
        self.assertEqual(notes.count("café sem açúcar"), 1)  # repeated fact, casefolded
        self.assertIn("Projeto do Jarvis 2.0: Reforma 0", notes)
        self.assertIn("Próximo passo: Escolher fornecedor", notes)
        self.assertIn("Reunião do Jarvis 2.0: Planejamento 0", notes)
        self.assertNotIn("transcrição", notes)
        self.assertNotIn("não é um fato", notes)
        items = self.agenda.read()["items"].values()
        self.assertEqual(sorted(i["spec"]["message"] for i in items), ["Academia 0", "Dentista 0"])
        for item in items:
            self.assertEqual(item["status"], "scheduled")
            self.assertGreater(item["due"], NOW)
        gym = next(i for i in items if i["spec"]["message"] == "Academia 0")
        when = datetime.fromtimestamp(gym["due"], ZoneInfo("America/Sao_Paulo"))
        self.assertEqual((when.hour, when.minute), (7, 30))
        self.assertIn(when.weekday(), (0, 2, 4))
        self.assertEqual(len(self.workouts.records()), 2)
        # A second confirmation of the same source adds nothing.
        again = self.service.prepare("import", {"path": str(self.source)})["preview"]
        self.assertEqual(again["counts"]["notes"], 0)
        self.assertEqual(again["counts"]["agenda"], 0)
        self.assertEqual(again["already"], {"facts": 2, "projects": 1, "meetings": 1, "agenda": 2})
        receipt = self.confirm(self.service.prepare("import", {"path": str(self.source)}))
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertEqual(len(self.notes.list()), 3)
        self.assertEqual(len(self.agenda.read()["items"]), 2)
        self.assertEqual(len(self.workouts.records()), 2)
        self.assertEqual(self.service.status()["runs"][-1]["notes"], 0)

    def test_backup_and_profile_zips_give_the_same_import(self):
        backup = legacy_backup(self.source, self.root / "backup-2.0.zip")
        profile = legacy_profile(self.source, self.root / "perfil-2.0.zip")
        folder = self.service.prepare("import", {"path": str(self.source)})["preview"]
        for path, kind in ((backup, "backup"), (profile, "perfil")):
            preview = self.service.prepare("import", {"path": str(path)})["preview"]
            self.assertEqual(preview["kind"], kind)
            self.assertEqual(preview["counts"], folder["counts"])
            self.assertEqual(preview["created_at"], "2030-03-16T12:00:00+00:00")
            self.service.discard()
        receipt = self.confirm(self.service.prepare("import", {"path": str(profile)}))
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        self.assertEqual(len(self.notes.list()), 3)

    def test_a_backup_whose_bytes_differ_from_the_manifest_is_refused(self):
        backup = legacy_backup(self.source, self.root / "backup.zip")
        tampered = self.root / "alterado.zip"
        with zipfile.ZipFile(backup) as old, zipfile.ZipFile(tampered, "w") as new:
            for info in old.infolist():
                data = old.read(info)
                if info.filename == "projects.json":
                    data = data.replace(b"Reforma", b"Reformx")
                new.writestr(info, data)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.service.prepare("import", {"path": str(tampered)})
        extra = self.root / "extra.zip"
        with zipfile.ZipFile(backup) as old, zipfile.ZipFile(extra, "w") as new:
            for info in old.infolist():
                new.writestr(info, old.read(info))
            new.writestr("plugins/malicioso.py", b"print(1)")
        with self.assertRaisesRegex(ValueError, "difere do manifesto"):
            self.service.prepare("import", {"path": str(extra)})
        escape = self.root / "fuga.zip"
        with zipfile.ZipFile(escape, "w") as archive:
            manifest = {
                "schema_version": 1,
                "files": [{"path": "../fora.json", "bytes": 2, "sha256": "0" * 64}],
            }  # noqa: E501
            archive.writestr("manifest.json", json.dumps(manifest))
            archive.writestr("../fora.json", b"{}")
        with self.assertRaisesRegex(ValueError, "arquivo inválido"):
            self.service.prepare("import", {"path": str(escape)})
        self.assertFalse((self.workspace / "notes").exists())

    def test_a_source_changed_after_the_review_writes_nothing(self):
        review = self.service.prepare("import", {"path": str(self.source)})
        facts = self.source / "memory_db/facts.json"
        facts.write_text(facts.read_text(encoding="utf-8").replace("café", "chá"), encoding="utf-8")  # noqa: E501
        receipt = self.confirm(review)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIn("mudou", receipt.message)
        self.assertEqual(self.notes.list(), ())
        self.assertEqual(self.agenda.read()["items"], {})
        self.assertFalse((self.workspace / "legacy-import.json").exists())

    def test_reviews_are_single_use_and_discardable(self):
        review = self.service.prepare("import", {"path": str(self.source)})
        self.assertEqual(self.confirm(review).state, EffectState.CONFIRMED)
        with self.assertRaises(ValueError):
            self.service.action(
                {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}
            )  # noqa: E501
        other = self.service.prepare("import", {"path": str(self.source)})
        self.service.discard()
        with self.assertRaises(ValueError):
            self.confirm(other)

    def test_links_relative_paths_and_empty_sources_are_refused(self):
        for bad in ("Jarvis2.0", "", "\\\\servidor\\dados", str(self.root / "nada.txt")):
            with self.assertRaises(ValueError):
                self.service.prepare("import", {"path": bad})
        if hasattr(os, "symlink"):
            outside = legacy_folder(self.root / "outra")
            (self.source / "projects.json").unlink()
            try:
                os.symlink(outside / "projects.json", self.source / "projects.json")
            except OSError:
                pass
            else:
                with self.assertRaisesRegex(ValueError, "link simbólico"):
                    self.service.prepare("import", {"path": str(self.source)})
        empty = self.root / "vazia"
        empty.mkdir()
        with self.assertRaisesRegex(ValueError, "Nada para importar"):
            self.service.prepare("import", {"path": str(empty)})

    def test_the_import_survives_a_3_0_backup_and_restore(self):
        receipt = self.confirm(self.service.prepare("import", {"path": str(self.source)}))
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        archive = LocalBackupService(self.workspace).create(self.root / "jarvis3.zip")
        with zipfile.ZipFile(archive) as backup:
            self.assertIn("legacy-import.json", backup.namelist())
        fresh = self.root / "restaurado"
        fresh.mkdir()
        LocalBackupService(fresh).restore(archive)
        restored = self.make(fresh)
        self.assertEqual(len(self.notes.list()), 3)
        self.assertEqual(len(self.agenda.read()["items"]), 2)
        self.assertEqual(len(self.workouts.records()), 2)
        again = restored.prepare("import", {"path": str(self.source)})["preview"]
        self.assertEqual(again["counts"]["notes"], 0)  # the ledger came along
        self.assertEqual(again["counts"]["agenda"], 0)

    def test_the_3_0_backup_points_a_2_0_backup_to_the_importer(self):
        backup = legacy_backup(self.source, self.root / "backup-2.0.zip")
        with self.assertRaisesRegex(BackupError, "Importar do Jarvis 2.0"):
            LocalBackupService(self.workspace).preview(backup)
