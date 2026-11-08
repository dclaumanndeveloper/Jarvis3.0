import json
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from jarvis_core.agenda import LocalAgenda, next_occurrence, wall_stamp
from jarvis_core.backups import LocalBackupService
from jarvis_core.productivity import ProductivityHub
from jarvis_core.receipts import EffectState
from jarvis_core.tasks import LocalTaskExecutor
from regression_helpers import OfflineCase, proposal


class AgendaTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.now = [wall_stamp("2030-01-01T12:00", "UTC")]
        self.inbox = ProductivityHub(self.root, LocalTaskExecutor(self.root / "tasks"))
        self.agenda = LocalAgenda(self.root, self.inbox, clock=lambda: self.now[0])

    def review(self, message="Beber água", **changes):
        spec = {
            "message": message,
            "local": "2030-01-01T12:01",
            "zone": "UTC",
            "fold": 0,
            "weekdays": [],
        }
        return self.agenda.prepare("create", {"spec": {**spec, **changes}})

    def apply(self, review):
        return self.agenda(
            proposal("agenda", "apply", {key: review[key] for key in ("draft_id", "draft_hash")})
        )

    def add(self, **changes):
        self.assertEqual(self.apply(self.review(**changes)).state, EffectState.CONFIRMED)
        return self.agenda.snapshot()["items"][0]

    def test_review_has_no_persistence_or_delivery_and_is_one_use(self):
        review = self.review()
        self.assertFalse(self.agenda.path.exists())
        self.assertFalse((self.root / "productivity.json").exists())
        self.assertEqual(self.apply(review).state, EffectState.CONFIRMED)
        self.assertEqual(self.apply(review).state, EffectState.FAILED)

    def test_hash_mutation_expiry_and_discard_cannot_authorize(self):
        review = self.review()
        self.assertEqual(self.apply({**review, "draft_hash": "changed"}).state, EffectState.FAILED)
        review["item"]["spec"]["message"] = "UI mutation cannot change sealed draft"
        self.assertEqual(self.apply(review).state, EffectState.CONFIRMED)
        self.assertEqual(self.agenda.snapshot()["items"][0]["spec"]["message"], "Beber água")
        review = self.review(message="Other")
        with patch("jarvis_core.agenda.time.monotonic", return_value=10**20):
            self.assertEqual(self.apply(review).state, EffectState.FAILED)
        review = self.review(message="Discard")
        self.agenda.discard()
        self.assertEqual(self.apply(review).state, EffectState.FAILED)

    def test_due_delivery_is_local_and_exactly_once(self):
        item = self.add()
        self.now[0] = item["due"]
        receipts = self.agenda.tick()
        self.assertEqual(receipts[0][1].state, EffectState.CONFIRMED)
        self.assertEqual(len(self.inbox.read()["items"]), 1)
        self.assertEqual(self.agenda.tick(), [])
        self.assertEqual(self.agenda.snapshot()["items"][0]["history"][0]["status"], "delivered")

    def test_restart_never_replays_overdue_and_requires_revision(self):
        item = self.add()
        self.now[0] = item["due"] + 1
        receipts = self.agenda.recover()
        self.assertEqual(receipts[0][1].state, EffectState.FAILED)
        self.assertEqual(self.agenda.snapshot()["items"][0]["status"], "missed")
        self.assertEqual(self.inbox.read()["items"], {})
        self.assertEqual(self.agenda.tick(), [])

    def test_sleep_longer_than_grace_does_not_emit_retroactively(self):
        item = self.add()
        self.now[0] = item["due"] + 61
        self.agenda.tick()
        self.assertEqual(self.inbox.read()["items"], {})
        self.assertEqual(self.agenda.snapshot()["items"][0]["status"], "missed")

    def test_interrupted_claim_is_uncertain_without_inbox_retry(self):
        item = self.add()
        data = self.agenda.read()
        data["items"][item["id"]]["history"] = [{"at": item["due"], "status": "claimed"}]
        self.agenda._write(data)
        self.assertEqual(self.agenda.recover()[0][1].state, EffectState.UNCERTAIN)
        self.assertEqual(self.agenda.snapshot()["items"][0]["status"], "uncertain")
        self.assertEqual(self.inbox.read()["items"], {})

    def test_inbox_failure_is_uncertain_and_not_retried(self):
        item = self.add()
        self.now[0] = item["due"]
        with patch.object(self.agenda, "inbox", side_effect=OSError("offline")) as sink:
            self.assertEqual(self.agenda.tick()[0][1].state, EffectState.UNCERTAIN)
            self.agenda.tick()
            self.assertEqual(sink.call_count, 1)

    def test_claim_persisted_before_effect_and_write_failure_never_delivers(self):
        item = self.add()
        self.now[0] = item["due"]
        with (
            patch.object(self.agenda, "_write", side_effect=OSError("disk full")),
            patch.object(self.agenda, "inbox") as sink,
        ):
            self.assertEqual(self.agenda.tick()[0][1].state, EffectState.UNCERTAIN)
            sink.assert_not_called()
        self.assertTrue(self.agenda.paused)

    def test_after_delivery_write_failure_recovers_without_redelivery(self):
        item = self.add()
        self.now[0] = item["due"]
        original = self.agenda._write
        calls = []

        def write(data):
            calls.append(None)
            if len(calls) == 2:
                raise OSError("crash after inbox")
            original(data)

        with patch.object(self.agenda, "_write", side_effect=write):
            self.assertEqual(self.agenda.tick()[0][1].state, EffectState.UNCERTAIN)
        self.agenda.recover()
        self.assertEqual(len(self.inbox.read()["items"]), 1)
        self.assertEqual(self.agenda.snapshot()["items"][0]["status"], "uncertain")

    def test_duplicate_and_stale_revision_cannot_overwrite(self):
        first, duplicate = self.review(), self.review()
        self.assertEqual(self.apply(first).state, EffectState.CONFIRMED)
        self.assertEqual(self.apply(duplicate).state, EffectState.FAILED)
        item = self.agenda.snapshot()["items"][0]
        parameters = {"id": item["id"], "revision": item["revision"]}
        first = self.agenda.prepare("cancel", parameters)
        stale = self.agenda.prepare("postpone", {**parameters, "seconds": 60})
        self.assertEqual(self.apply(first).state, EffectState.CONFIRMED)
        self.assertEqual(self.apply(stale).state, EffectState.FAILED)

    def test_weekly_recurs_but_postponing_does_not_change_civil_schedule(self):
        item = self.add(weekdays=[1])  # 2030-01-01 is Tuesday.
        postponed = self.agenda.prepare(
            "postpone", {"id": item["id"], "revision": item["revision"], "seconds": 120}
        )
        self.apply(postponed)
        self.now[0] += 120
        self.agenda.tick()
        item = self.agenda.snapshot()["items"][0]
        self.assertEqual(item["due_iso"], "2030-01-08T12:01:00+00:00")
        self.assertEqual(item["status"], "scheduled")

    def test_dst_gap_rejected_and_fold_review_distinguishes_instants(self):
        with self.assertRaises(ValueError):
            wall_stamp("2030-03-10T02:30", "America/New_York")
        first = wall_stamp("2030-11-03T01:30", "America/New_York", 0)
        second = wall_stamp("2030-11-03T01:30", "America/New_York", 1)
        self.assertEqual(second - first, 3600)
        spec = {"local": "2030-03-03T02:30", "zone": "America/New_York", "fold": 0, "weekdays": [6]}
        after = wall_stamp("2030-03-09T12:00", "America/New_York")
        next_date = datetime.fromtimestamp(next_occurrence(spec, after), ZoneInfo(spec["zone"]))
        self.assertEqual(next_date.strftime("%Y-%m-%d %H:%M"), "2030-03-17 02:30")

    def test_invalid_zone_dates_days_and_past_are_rejected(self):
        for changes in (
            {"zone": "Missing/Zone"},
            {"local": "2030-02-30T12:00"},
            {"weekdays": [True]},
            {"weekdays": [2]},
            {"fold": True},
            {"local": "2029-01-01T12:00"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.review(**changes)

    def test_parser_stages_relative_weekly_and_dated_without_effect(self):
        for text in (
            "Jarvis, criar compromisso água em 2 minutos",
            "criar compromisso reunião toda segunda às 09:00",
            "criar compromisso teste para 2030-02-01 às 14:00",
        ):
            review = self.agenda.parse(text, "America/Sao_Paulo")
            self.assertIn("draft_hash", review)
            self.assertFalse(self.agenda.path.exists())
        self.assertTrue(self.agenda.parse("minha agenda", "UTC")["listing"])

    def test_parser_cancel_postpone_resume_and_ambiguous_name(self):
        item = self.add(weekdays=[1])
        self.apply(self.agenda.parse("cancelar compromisso Beber água", "UTC"))
        self.assertEqual(self.agenda.snapshot()["items"][0]["status"], "cancelled")
        self.apply(self.agenda.parse("retomar compromisso " + item["id"][:8], "UTC"))
        self.apply(self.agenda.parse("adiar compromisso Beber água em 2 horas", "UTC"))
        self.apply(
            self.agenda.parse("reagendar compromisso Beber água para 2030-01-08 às 14:00", "UTC")
        )
        self.apply(self.review(local="2030-01-02T12:01"))
        with self.assertRaises(ValueError):
            self.agenda.parse("cancelar compromisso Beber água", "UTC")

    def test_cancel_then_remove_and_project_isolation(self):
        item = self.add()
        params = {"id": item["id"], "revision": item["revision"]}
        with self.assertRaises(ValueError):
            self.agenda.prepare("remove", params)
        other = LocalAgenda(self.root / "other", self.inbox, clock=lambda: self.now[0])
        with self.assertRaises(ValueError):
            other.prepare("cancel", params)
        self.apply(self.agenda.prepare("cancel", params))
        item = self.agenda.snapshot()["items"][0]
        self.apply(self.agenda.prepare("remove", {"id": item["id"], "revision": item["revision"]}))
        self.assertEqual(self.agenda.snapshot()["items"], [])

    def test_backup_roundtrip_and_recovery_invalidate_pending_review(self):
        item = self.add()
        pending = self.review(message="Not authorized after restore")
        backups = LocalBackupService(self.root)
        archive = backups.create(self.root / "exports" / "agenda.zip")
        self.assertIn("agenda.json", backups.preview(archive)["files"])
        self.agenda.path.unlink()
        backups.restore(archive)
        self.now[0] = item["due"] + 100
        self.agenda.recover()
        self.assertEqual(self.apply(pending).state, EffectState.FAILED)
        self.assertEqual(self.agenda.snapshot()["items"][0]["status"], "missed")
        self.assertEqual(self.inbox.read()["items"], {})

    def test_corrupt_storage_pauses_without_overwrite(self):
        self.agenda.path.write_text('{"version": "invalid"}', encoding="utf-8")
        original = self.agenda.path.read_bytes()
        self.assertEqual(self.agenda.recover()[0][1].state, EffectState.UNCERTAIN)
        self.assertTrue(self.agenda.paused)
        self.assertEqual(self.agenda.path.read_bytes(), original)

        # Malformed local data must not escape tick and terminate the API loop.
        self.agenda.path.write_text("[" * 5000 + "]" * 5000, encoding="utf-8")
        original = self.agenda.path.read_bytes()
        self.assertEqual(self.agenda.recover()[0][1].state, EffectState.UNCERTAIN)
        self.assertTrue(self.agenda.paused)
        self.assertEqual(self.agenda.path.read_bytes(), original)

    def test_limits_and_malformed_commands_never_execute(self):
        for text in (
            "criar compromisso água em 0 segundos",
            "criar compromisso água todo dia às 99:99",
            "apagar todo o computador",
            "x" * 2201,
        ):
            with self.subTest(text=text[:50]), self.assertRaises(ValueError):
                self.agenda.parse(text, "UTC")
        for index in range(10):
            self.review(message=str(index))
        with self.assertRaises(ValueError):
            self.review(message="Eleventh")
        self.assertFalse(self.agenda.path.exists())

    def test_symlink_storage_is_rejected(self):
        outside = self.root / "original.json"
        outside.write_text(json.dumps({"version": 1, "items": {}}), encoding="utf-8")
        try:
            self.agenda.path.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("Symlink creation not permitted on this platform")
        with self.assertRaises(ValueError):
            self.review()
        self.assertEqual(json.loads(outside.read_text())["items"], {})
