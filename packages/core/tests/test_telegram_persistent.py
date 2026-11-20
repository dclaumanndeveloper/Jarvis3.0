"""Persistent send grants: resume only inside the period and cap, never repeat a doubtful send."""

import json
import threading
from unittest.mock import patch

from jarvis_core.receipts import EffectState
from jarvis_core.telegram import Telegram
from jarvis_core.telegram_auto import MAX_MESSAGES, TelegramAuto
from test_telegram_auto import START, AutoCase, FakeSender, FlowBase, item

DAY = 86400.0


class PersistentCase(AutoCase):
    def setUp(self):
        super().setUp()
        self.store = self.root / "telegram-auto.json"
        self.build()

    def build(self):
        """(Re)create the scheduler as a fresh process would: same disk, same clock."""
        self.auto = TelegramAuto(
            self.inbox, self.sender, clock=lambda: self.now[0], store=self.store
        )

    def restart(self):
        self.auto.close()
        self.build()
        self.auto.restore()
        self.drain()

    def arm(self, days=2, kinds=("manual",), briefing=None):
        return self.auto.arm(24, list(kinds), briefing, days)

    def stored(self):
        return json.loads(self.store.read_text(encoding="utf-8"))


class ArmingTests(PersistentCase):
    def test_a_persistent_grant_is_written_with_its_limits_and_no_text(self):
        self.inbox.items.append(item("novo-1", title="Segredo do chefe", body="Corpo privado"))
        grant = self.arm(days=3)
        self.assertEqual((grant["days"], grant["messages"]), (3, 3 * MAX_MESSAGES))
        self.assertEqual(self.auto.status()["until"], START + 3 * DAY)
        data = self.stored()
        self.assertEqual(data["remaining"], 3 * MAX_MESSAGES)
        self.assertEqual(sorted(data["baseline"]), ["antigo", "novo-1"])
        self.assertNotIn("Segredo", self.store.read_text())
        self.assertNotIn("Corpo", self.store.read_text())
        self.assertTrue(self.auto.status()["persistent"])

    def test_a_ram_only_grant_writes_nothing_and_replaces_an_older_file(self):
        self.arm()
        self.assertTrue(self.store.exists())
        self.auto.arm(2, ["manual"])
        self.assertFalse(self.store.exists())
        self.assertFalse(self.auto.status()["persistent"])

    def test_days_are_validated_and_need_a_store(self):
        for days in (0, 8, -1, True, "2", 1.5):
            with self.assertRaises(ValueError, msg=days):
                self.arm(days=days)
        self.assertFalse(self.store.exists())
        self.assertFalse(self.auto.status()["armed"])
        bare = TelegramAuto(self.inbox, self.sender, clock=lambda: self.now[0])
        with self.assertRaises(ValueError):
            bare.arm(24, ["manual"], None, 2)

    def test_a_grant_that_cannot_be_written_is_refused(self):
        self.store.mkdir()  # a directory where the file must go
        with self.assertRaises(ValueError) as caught:
            self.arm()
        self.assertIn("nada foi autorizado", str(caught.exception))
        self.assertFalse(self.auto.status()["armed"])

    def test_an_oversized_inbox_refuses_the_persistent_grant(self):
        self.inbox.items = [item(f"i{n}") for n in range(2001)]
        with self.assertRaises(ValueError):
            self.arm()
        self.assertFalse(self.store.exists())

    def test_stop_and_every_end_remove_the_file(self):
        self.arm()
        self.auto.stop()
        self.assertFalse(self.store.exists())
        self.arm()
        self.advance(2 * DAY + 1)
        self.auto.tick()
        self.assertEqual(self.auto.status()["state"], "expired")
        self.assertFalse(self.store.exists())
        self.arm(days=1)
        self.sender.failure = RuntimeError("falha")
        self.inbox.items.append(item("novo"))
        self.step()
        self.assertEqual(self.auto.status()["state"], "uncertain")
        self.assertFalse(self.store.exists())

    def test_stopping_with_no_grant_still_removes_a_stray_file(self):
        self.store.write_text("{}", encoding="utf-8")
        self.auto.stop()
        self.assertFalse(self.store.exists())

    def test_closing_keeps_the_file_so_a_restart_can_resume(self):
        self.arm()
        self.auto.close()
        self.assertTrue(self.store.exists())


class ResumeTests(PersistentCase):
    def test_a_restart_resumes_inside_the_period_without_resending(self):
        self.arm()
        self.inbox.items.append(item("a", title="Primeira"))
        self.step()
        self.assertEqual(self.sender.texts, ["Primeira\nTexto"])
        self.restart()
        status = self.auto.status()
        self.assertEqual(
            (status["armed"], status["resumed"], status["sent"], status["remaining"]),
            (True, True, 1, 2 * MAX_MESSAGES - 1),
        )
        self.assertIn("auto_resume", [r.evidence.get("kind") for _, r in self.recorded])
        self.step()
        self.assertEqual(
            len(self.sender.texts), 1, "the item sent before the restart is not repeated"
        )
        self.inbox.items.append(item("b", title="Segunda"))
        self.step()
        self.assertEqual(self.sender.texts[-1], "Segunda\nTexto")
        self.assertEqual(self.auto.status()["sent"], 2)

    def test_items_created_while_the_app_was_closed_count_as_new(self):
        self.arm()
        self.auto.close()
        self.inbox.items.append(item("durante", title="Enquanto fechado"))
        self.advance(3600)
        self.restart()
        self.step()
        self.assertEqual(self.sender.texts, ["Enquanto fechado\nTexto"])

    def test_the_message_cap_survives_a_restart(self):
        self.arm(days=1)
        for number in range(MAX_MESSAGES - 1):
            self.inbox.items.append(item(f"n{number}"))
            self.step()
        self.restart()
        self.inbox.items.append(item("ultima"))
        self.step()
        self.inbox.items.append(item("alem"))
        self.step()
        self.assertEqual(len(self.sender.texts), MAX_MESSAGES)
        self.assertEqual(self.auto.status()["state"], "exhausted")

    def test_after_the_deadline_nothing_resumes_or_is_sent(self):
        self.arm(days=1)
        self.auto.close()
        self.inbox.items.append(item("tarde"))
        self.advance(DAY + 60)
        self.restart()
        self.step()
        self.assertEqual(
            (self.auto.status()["armed"], self.auto.status()["state"]), (False, "expired")
        )
        self.assertEqual(self.sender.texts, [])
        self.assertFalse(self.store.exists())
        self.assertEqual(self.states(), [EffectState.CONFIRMED])

    def test_a_send_in_flight_at_shutdown_ends_as_uncertain_and_is_never_repeated(self):
        self.arm()
        self.inbox.items.append(item("voo", title="Em voo"))
        gate = self.sender.gate = threading.Event()
        self.advance(31)
        self.auto.tick()  # claims the item, writes the marker, starts the thread, then blocks
        self.assertTrue(self.stored()["inflight"])
        self.assertEqual(self.sender.texts, ["Em voo\nTexto"])
        second = TelegramAuto(self.inbox, FakeSender(), clock=lambda: self.now[0], store=self.store)
        second.restore()
        second.drain_audit(lambda s, r: self.recorded.append((s, r)))
        self.assertEqual(second.status()["state"], "uncertain")
        self.assertFalse(second.status()["armed"])
        self.assertFalse(self.store.exists())
        self.assertEqual(self.states(), [EffectState.UNCERTAIN])
        self.advance(100)
        second.tick()
        self.assertEqual(second._send.texts, [], "the doubtful item is not sent again")
        gate.set()
        self.auto._thread.join(5)
        self.auto.stop()

    def test_the_marker_is_cleared_once_the_outcome_is_known(self):
        self.arm()
        self.inbox.items.append(item("a"))
        self.step()
        self.assertFalse(self.stored()["inflight"])
        self.restart()
        self.assertTrue(self.auto.status()["armed"])

    def test_the_claim_must_reach_the_disk_before_any_send(self):
        self.arm()
        self.inbox.items.append(item("a"))
        self.advance(31)
        with patch.object(self.auto, "_persist", side_effect=ValueError("disco")):
            self.auto.tick()
        self.assertEqual(self.sender.texts, [])
        self.assertEqual(self.auto.status()["state"], "stopped")
        self.assertFalse(self.auto.status()["armed"])

    def test_a_restored_grant_that_the_vault_refuses_ends_without_retry(self):
        self.arm()
        self.restart()
        self.sender.failure = type("Refusal", (Exception,), {"applied": False})()
        self.inbox.items.append(item("a"))
        self.step()
        self.step()
        self.assertEqual(len(self.sender.texts), 1)
        self.assertEqual(self.auto.status()["state"], "stopped")
        self.assertFalse(self.store.exists())


class UntrustedFileTests(PersistentCase):
    def good(self):
        self.arm()
        data = self.stored()
        self.auto.close()
        return data

    def assertDiscarded(self, content):
        self.store.write_text(content, encoding="utf-8")
        self.build()
        self.auto.restore()
        self.drain()
        self.assertFalse(self.auto.status()["armed"])
        self.assertFalse(self.store.exists())
        self.assertEqual(self.states()[-1], EffectState.FAILED)
        self.assertTrue(self.recorded[-1][1].evidence.get("execution_skipped"))
        self.step()
        self.assertEqual(self.sender.texts, [])

    def test_broken_or_altered_files_are_discarded_without_sending(self):
        data = self.good()
        base = dict(data)
        cases = {
            "json": "{não é json",
            "list": "[]",
            "version": json.dumps({**base, "version": 2}),
            "extra": json.dumps({**base, "extra": 1}),
            "missing": json.dumps({k: v for k, v in base.items() if k != "kinds"}),
            "negative": json.dumps({**base, "remaining": -1}),
            "too many": json.dumps({**base, "remaining": 10_000}),
            "kind": json.dumps({**base, "kinds": ["shell"]}),
            "empty": json.dumps({**base, "kinds": [], "briefing": None}),
            "future": json.dumps({**base, "until": START + 30 * DAY}),
            "ids": json.dumps({**base, "baseline": [1, 2]}),
            "long id": json.dumps({**base, "claimed": ["x" * 101]}),
            "many": json.dumps({**base, "baseline": [f"i{n}" for n in range(2001)]}),
            "flag": json.dumps({**base, "inflight": "no"}),
            "briefing": json.dumps(
                {
                    **base,
                    "briefing": {
                        "at": "08:00",
                        "zone": "Marte/Olimpo",
                        "due": 1,
                        "state": "pending",
                    },
                }
            ),
            "briefing state": json.dumps(
                {**base, "briefing": {"at": "08:00", "zone": "UTC", "due": 1, "state": "hack"}}
            ),
            "huge": " " * 1_000_001,
        }
        for name, content in cases.items():
            self.recorded.clear()
            with self.subTest(name):
                self.assertDiscarded(content)


class DailyBriefingTests(PersistentCase):
    """START is 08:00 UTC; the summary is due at 09:00 every day."""

    def test_the_summary_repeats_daily_inside_the_period_only(self):
        self.arm(days=3, kinds=(), briefing=("09:00", "UTC"))
        self.advance(3600)
        self.step(1)
        self.assertEqual(self.sender.texts, ["Resumo do projeto\nTarefas: 2"])
        self.assertEqual(self.auto.status()["briefing"]["state"], "pending")
        self.assertTrue(self.auto.status()["armed"])
        self.advance(DAY - 600)
        self.step(1)  # a few minutes before the next 09:00: not yet
        self.assertEqual(len(self.sender.texts), 1)
        self.advance(700)
        self.step(1)
        self.assertEqual(len(self.sender.texts), 2)
        self.assertEqual(self.auto.status()["state"], "armed")
        self.advance(DAY)
        self.step(1)
        self.assertEqual(len(self.sender.texts), 3)
        # The third summary was the last that fits the period: nothing is scheduled after it.
        self.assertEqual(self.auto.status()["state"], "completed")
        self.assertFalse(self.store.exists())

    def test_a_one_shot_summary_still_ends_the_grant(self):
        self.auto.arm(4, [], ("09:00", "UTC"))
        self.advance(3600)
        self.step(1)
        self.assertEqual(self.auto.status()["state"], "completed")

    def test_days_missed_while_closed_are_not_caught_up(self):
        self.arm(days=4, kinds=(), briefing=("09:00", "UTC"))
        self.auto.close()
        self.advance(2 * DAY + 3600 + 4000)  # back long after the second summary was due
        self.restart()
        self.step(1)
        self.assertEqual(self.sender.texts, [], "a late summary is missed, not sent")
        self.assertEqual(self.auto.status()["briefing"]["state"], "pending")
        self.assertEqual(
            self.recorded[-1][1].evidence.get("kind"), "auto_briefing", "the miss is audited"
        )
        self.advance(DAY - 3940)  # just after the next 09:00
        self.step(1)
        self.assertEqual(len(self.sender.texts), 1)


class ServiceTests(FlowBase):
    def authorize(self, **extra):
        return self.apply(
            self.telegram.prepare("authorize", {"hours": 24, "kinds": ["manual"], **extra})
        )

    def restart(self):
        self.telegram.close()
        self.telegram = Telegram(
            self.root,
            self.registry,
            self.hub,
            worker=self.worker,
            clock=lambda: self.now[0],
        )

    def test_the_review_explains_persistence_and_binds_the_days(self):
        self.connect()
        plain = self.telegram.prepare("authorize", {"hours": 24, "kinds": ["manual"]})
        self.assertIn("só nesta sessão", plain["preview"]["effect"])
        review = self.telegram.prepare(
            "authorize", {"hours": 24, "kinds": ["manual"], "persist_days": 3}
        )
        preview = review["preview"]
        self.assertEqual((preview["persist_days"], preview["hours"]), (3, 72))
        for phrase in (
            "fora do backup",
            "nunca o texto",
            "retomada",
            "não é repetido",
            "72 mensagens",
        ):
            self.assertIn(phrase, preview["effect"])
        self.assertNotIn("só nesta sessão", preview["effect"])
        with self.assertRaises(ValueError):
            self.telegram.prepare(
                "authorize", {"hours": 24, "kinds": ["manual"], "persist_days": 9}
            )
        self.assertFalse((self.root / "telegram-auto.json").exists())
        receipt = self.apply(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertIn("Persistente por 3 dia(s)", receipt.message)
        self.assertTrue((self.root / "telegram-auto.json").exists())

    def test_a_new_process_resumes_and_a_project_reset_revokes(self):
        self.connect()
        self.add_item("Já existia")
        self.assertEqual(self.authorize(persist_days=2).state, EffectState.CONFIRMED)
        self.restart()
        status = self.telegram.status()["auto"]
        self.assertEqual(
            (status["armed"], status["persistent"], status["resumed"]), (True, True, True)
        )
        self.add_item("Depois do reinício")
        self.tick()
        sent = [call["text"] for call in self.calls if call["action"] == "send"]
        self.assertEqual(sent, ["Depois do reinício"])
        self.telegram.reset()
        self.assertFalse((self.root / "telegram-auto.json").exists())
        self.restart()
        self.assertFalse(self.telegram.status()["auto"]["armed"])

    def test_changing_the_connection_revokes_the_persistent_grant(self):
        self.connect()
        self.authorize(persist_days=2)
        self.assertTrue((self.root / "telegram-auto.json").exists())
        self.apply(self.telegram.prepare("disconnect", {}))
        self.assertFalse((self.root / "telegram-auto.json").exists())
        self.assertFalse(self.telegram.status()["auto"]["armed"])

    def test_the_grant_file_is_not_part_of_a_backup(self):
        from jarvis_core.backups import LocalBackupService

        self.assertNotIn("telegram-auto.json", LocalBackupService._ROOTS)
