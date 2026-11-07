from contextlib import closing
import sqlite3
from threading import Event
import zipfile

from defusedxml.common import EntitiesForbidden

from regression_helpers import OfflineCase, proposal
from jarvis_core.apple_health import AppleHealth
from jarvis_core import apple_health_importer as adapter
from jarvis_core.receipts import EffectState


class AppleHealthRegressionTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.destination = self.root / "health.sqlite3"
        self.source = self.root / "export.xml"
        self.source.write_text(
            '<HealthData><Record type="HKQuantityTypeIdentifierStepCount" value="123" unit="count" sourceName="Fictício" startDate="2026-01-01 10:00:00 +0000" endDate="2026-01-01 10:01:00 +0000"/></HealthData>',
            encoding="utf-8",
        )

    def prepare(self):
        stage = adapter.prepare_import(self.source, self.destination)
        self.addCleanup(stage.close)
        return stage

    def test_preview_is_read_only_and_reimport_deduplicates(self):
        preview = self.prepare()
        self.assertEqual(preview.total, 1)
        self.assertFalse(self.destination.exists())
        self.assertEqual(adapter.commit_import(preview), 1)
        second = self.prepare()
        self.assertEqual(second.already_present, 1)
        self.assertEqual(adapter.commit_import(second), 0)
        with closing(sqlite3.connect(self.destination)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM health_item").fetchone()[0], 1)

    def test_cancel_after_staging_rolls_back_all_rows(self):
        preview, cancel = self.prepare(), Event()

        def progress(count):
            cancel.set()

        with self.assertRaises(adapter.ImportCancelled):
            adapter.commit_import(preview, cancel=cancel, progress=progress)
        with closing(sqlite3.connect(self.destination)) as db:
            self.assertIsNone(
                db.execute("SELECT name FROM sqlite_master WHERE name='health_item'").fetchone()
            )
        self.assertEqual(adapter.commit_import(preview), 1)

    def test_entities_and_ambiguous_zip_are_rejected_without_history(self):
        self.source.write_text(
            '<!DOCTYPE HealthData [<!ENTITY secret SYSTEM "file:///untrusted">]><HealthData>&secret;</HealthData>',
            encoding="utf-8",
        )
        with self.assertRaises(EntitiesForbidden):
            self.prepare()
        archive = self.root / "ambiguous.zip"
        with zipfile.ZipFile(archive, "w") as db:
            db.writestr("a/export.xml", "<HealthData/>")
            db.writestr("b/export.xml", "<HealthData/>")
        with self.assertRaises(ValueError):
            adapter.prepare_import(archive, self.destination)
        self.assertFalse(self.destination.exists())

    def test_cancelled_preview_and_other_project_cannot_be_imported(self):
        service = AppleHealth(self.root)
        self.addCleanup(service.close)
        service.preview(str(self.source))
        self.join(service)
        identifier = service.status()["preview_id"]
        self.assertIsNotNone(identifier)
        service.cancel()
        receipt = service(proposal("apple_health", "import_preview", {"preview_id": identifier}))
        self.assertEqual(receipt.state, EffectState.FAILED)
        other = AppleHealth(self.root / "other")
        self.addCleanup(other.close)
        self.assertEqual(
            other(proposal("apple_health", "import_preview", {"preview_id": identifier})).state,
            EffectState.FAILED,
        )
        self.assertFalse(self.destination.exists())
