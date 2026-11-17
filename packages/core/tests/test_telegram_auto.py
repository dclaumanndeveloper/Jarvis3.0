import json
import threading
import time
from dataclasses import asdict
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.local_api import LocalApiServer
from jarvis_core.productivity import ProductivityHub
from jarvis_core.receipts import EffectState
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from jarvis_core.tasks import LocalTaskExecutor
from jarvis_core.telegram import Telegram, TelegramError
from jarvis_core.telegram_auto import (
    BRIEFING_NOTE,
    MAX_MESSAGES,
    TelegramAuto,
    next_due,
    parse_briefing,
    validate,
)
from regression_helpers import OfflineCase, proposal

TOKEN = "123456789:" + "A" * 35
CHAT = "987654321"
START = 1_800_000_000.0


def item(identifier, kind="manual", title="Título", body="Texto", visible=True):
    return {"id": identifier, "kind": kind, "title": title, "body": body, "visible": visible}


class FakeInbox:
    def __init__(self, *items):
        self.items, self.failure, self.digest = list(items), None, "Resumo do projeto\nTarefas: 2"

    def snapshot(self):
        if self.failure is not None:
            raise self.failure
        return {"items": [dict(entry) for entry in self.items], "digest": self.digest}


class FakeSender:
    """Synthetic send: no vault, token or network."""

    def __init__(self):
        self.texts, self.failure, self.gate = [], None, None

    def __call__(self, text):
        self.texts.append(text)
        if self.gate is not None:
            self.gate.wait(5)
        if self.failure is not None:
            raise self.failure
        return {"ok": True, "message_id": len(self.texts), "chat": "…4321"}


class AutoCase(OfflineCase):
    def setUp(self):
        super().setUp()
        self.now = [START]
        self.inbox = FakeInbox(item("antigo", title="Já existia"))
        self.sender = FakeSender()
        self.auto = TelegramAuto(self.inbox, self.sender, clock=lambda: self.now[0])
        self.recorded = []

    def advance(self, seconds):
        self.now[0] += seconds

    def step(self, seconds=31):
        """Advance time, run one scheduler tick and wait for the sender thread."""
        self.advance(seconds)
        self.auto.tick()
        if self.auto._thread is not None:
            self.auto._thread.join(5)
        self.drain()

    def drain(self):
        self.auto.drain_audit(lambda summary, receipt: self.recorded.append((summary, receipt)))

    def states(self):
        return [receipt.state for _, receipt in self.recorded]


class BriefingTests(AutoCase):
    """START is 2027-01-15 08:00:00 UTC; the briefing is armed relative to that instant."""

    def test_validation_and_due_time_in_the_chosen_zone(self):
        self.assertEqual(validate(2, [], briefing=True), (2, ()))
        with self.assertRaises(ValueError):
            validate(2, [])
        self.assertIsNone(parse_briefing(None, None))
        self.assertEqual(parse_briefing("08:30", "America/Sao_Paulo"), ("08:30", "America/Sao_Paulo"))
        for at, zone in (
            ("8:30", "UTC"),
            ("24:00", "UTC"),
            ("08:60", "UTC"),
            ("08:30", None),
            ("08:30", ""),
            ("08:30", "Marte/Olimpo"),
            ("08:30", "../etc/passwd"),
            (None, "UTC"),
            (830, "UTC"),
        ):
            with self.assertRaises(ValueError, msg=(at, zone)):
                parse_briefing(at, zone)
        self.assertEqual(next_due("09:30", "UTC", START), START + 5400)
        self.assertEqual(next_due("08:00", "UTC", START), START + 86400)  # strictly after now
        self.assertEqual(next_due("07:00", "UTC", START), START + 23 * 3600)
        # 08:00 UTC is 05:00 in São Paulo (UTC-3 in January): 08:00 there is 11:00 UTC.
        self.assertEqual(next_due("08:00", "America/Sao_Paulo", START), START + 3 * 3600)

    def test_due_time_outside_the_period_is_refused(self):
        with self.assertRaises(ValueError) as raised:
            self.auto.arm(1, [], ("09:30", "UTC"))
        self.assertIn("depois do fim", str(raised.exception))
        self.assertFalse(self.auto.status()["armed"])
        grant = self.auto.arm(2, [], ("09:30", "UTC"))
        self.assertEqual(grant["briefing"], {"at": "09:30", "zone": "UTC"})
        self.assertEqual(self.auto.status()["briefing"]["state"], "pending")

    def test_briefing_is_sent_once_at_its_time_and_ends_a_briefing_only_grant(self):
        self.auto.arm(2, [], ("09:30", "UTC"))
        self.step(1800)  # 08:30: not yet
        self.assertEqual(self.sender.texts, [])
        self.step(3600)  # 09:30
        self.assertEqual(self.sender.texts, ["Resumo do projeto\nTarefas: 2"])
        self.assertEqual(self.auto.status()["state"], "completed")
        self.assertFalse(self.auto.status()["armed"])
        self.assertEqual(
            [receipt.evidence["kind"] for _, receipt in self.recorded],
            ["auto_briefing", "auto_end"],
        )
        self.assertNotIn("Tarefas", json.dumps([r.message for _, r in self.recorded]))
        for _ in range(3):
            self.step(3600)
        self.assertEqual(len(self.sender.texts), 1)

    def test_briefing_plus_inbox_items_count_in_the_same_budget(self):
        self.auto.arm(4, ["manual"], ("09:30", "UTC"))
        self.inbox.items.append(item("novo", title="Lembrete", body="Agora"))
        self.step(31)
        self.assertEqual(self.sender.texts, ["Lembrete\nAgora"])
        self.step(3600)  # 09:00 + 31 s... advance to the briefing
        self.step(1800)
        self.assertEqual(self.sender.texts[-1], "Resumo do projeto\nTarefas: 2")
        status = self.auto.status()
        self.assertTrue(status["armed"])  # inbox origins keep the grant open
        self.assertEqual(status["briefing"]["state"], "sent")
        self.assertEqual(status["remaining"], MAX_MESSAGES - 2)
        self.assertEqual(status["sent"], 2)

    def test_a_briefing_later_than_thirty_minutes_is_missed_not_sent(self):
        self.auto.arm(3, [], ("09:00", "UTC"))
        self.advance(3600 + 1801)  # the app was asleep until 10:00:01
        self.auto.tick()
        self.drain()
        self.assertEqual(self.sender.texts, [])
        self.assertEqual(self.states(), [EffectState.FAILED, EffectState.CONFIRMED])
        self.assertIs(self.recorded[0][1].evidence["execution_skipped"], True)
        self.assertEqual(self.auto.status()["state"], "completed")

    def test_a_briefing_a_little_late_still_goes_out(self):
        self.auto.arm(3, [], ("09:00", "UTC"))
        self.step(3600 + 1200)
        self.assertEqual(len(self.sender.texts), 1)

    def test_long_summaries_are_cut_at_a_whole_line_with_a_visible_note(self):
        self.inbox.digest = "Resumo\n" + "\n".join(f"• Pendência {index}: " + "x" * 300 for index in range(30))
        self.auto.arm(2, [], ("09:30", "UTC"))
        self.step(5400)
        text = self.sender.texts[0]
        self.assertLessEqual(len(text), 4096)
        self.assertTrue(text.endswith(BRIEFING_NOTE))
        self.assertTrue(text[: -len(BRIEFING_NOTE)].rsplit("\n", 1)[-1].endswith("x" * 300))

    def test_refusal_uncertainty_and_unreadable_summary_never_retry(self):
        self.auto.arm(2, [], ("09:30", "UTC"))
        self.sender.failure = TelegramError(False, "rejected")
        self.step(5400)
        for _ in range(3):
            self.step(60)
        self.assertEqual(len(self.sender.texts), 1)
        self.assertEqual(self.states()[0], EffectState.FAILED)
        self.assertEqual(self.recorded[0][1].evidence["kind"], "auto_briefing")
        self.recorded.clear()
        self.sender.failure = None
        self.auto.arm(2, [], ("10:30", "UTC"))
        self.inbox.digest = ""
        self.step(3500)  # just past 10:30
        for _ in range(3):
            self.step(60)  # three unreadable attempts end the grant
        self.assertEqual(len(self.sender.texts), 1)  # nothing new was sent
        self.assertEqual(self.states(), [EffectState.FAILED])
        self.assertFalse(self.auto.status()["armed"])


class GrantTests(AutoCase):
    def test_validation_bounds_hours_and_kinds(self):
        self.assertEqual(validate(24, ["task", "manual"]), (24, ("manual", "task")))
        for hours in (0, 25, True, "24", 1.5, None):
            with self.assertRaises(ValueError, msg=hours):
                validate(hours, ["manual"])
        for kinds in ([], None, "manual", ["alert"], ["manual", "manual"], ["manual", 1], [["manual"]]):
            with self.assertRaises(ValueError, msg=kinds):
                validate(1, kinds)

    def test_only_new_matching_visible_items_are_sent_once(self):
        self.auto.arm(4, ["manual", "task"])
        self.step()
        self.assertEqual(self.sender.texts, [])
        self.inbox.items += [
            item("pagina", kind="page_monitor", title="Mudança"),
            item("adiado", title="Adiado", visible=False),
            item("lembrete", title="Beber água", body="Agora"),
            item("prazo", kind="task", title="Relatório", body="Prazo: 2030-01-02"),
        ]
        self.step()
        self.assertEqual(self.sender.texts, ["Beber água\nAgora"])
        self.step()
        self.assertEqual(self.sender.texts, ["Beber água\nAgora", "Relatório\nPrazo: 2030-01-02"])
        self.inbox.items[2]["visible"] = True
        self.step()
        self.assertEqual(self.sender.texts[-1], "Adiado\nTexto")
        for _ in range(3):
            self.step()
        self.assertEqual(len(self.sender.texts), 3)
        self.assertNotIn("Já existia\nTexto", self.sender.texts)
        self.assertNotIn("Mudança\nTexto", self.sender.texts)
        self.assertEqual(self.auto.status()["sent"], 3)

    def test_titles_without_body_and_unsendable_text_never_consume_the_budget(self):
        self.auto.arm(1, ["manual"])
        self.inbox.items += [item("a", title="Só título", body=""), item("b", title="", body=""), item("c", title="x\0y")]
        for _ in range(4):
            self.step()
        self.assertEqual(self.sender.texts, ["Só título"])
        self.assertEqual(self.auto.status()["remaining"], MAX_MESSAGES - 1)

    def test_spacing_poll_and_message_cap_are_enforced(self):
        self.auto.arm(24, ["manual"])
        self.inbox.items += [item(f"n{index}") for index in range(40)]
        self.advance(31)
        self.auto.tick()
        self.auto._thread.join(5)
        self.advance(5)
        self.auto.tick()
        self.assertEqual(len(self.sender.texts), 1)
        for _ in range(30):
            self.step()
        self.assertEqual(len(self.sender.texts), MAX_MESSAGES)
        self.assertEqual(self.auto.status()["state"], "exhausted")
        self.assertFalse(self.auto.status()["armed"])
        self.assertEqual(self.recorded[-1][1].evidence["sent"], MAX_MESSAGES)
        self.step()
        self.assertEqual(len(self.sender.texts), MAX_MESSAGES)

    def test_grant_expires_and_stop_revokes_without_confirmation(self):
        self.auto.arm(1, ["manual"])
        self.advance(3600)
        self.inbox.items.append(item("tarde"))
        self.step(1)
        self.assertEqual(self.sender.texts, [])
        self.assertEqual(self.auto.status()["state"], "expired")
        self.auto.arm(1, ["manual"])
        self.inbox.items.append(item("novo"))
        self.auto.stop()
        self.step()
        self.assertEqual(self.sender.texts, [])
        self.assertEqual(self.auto.status()["state"], "stopped")
        self.auto.stop()  # idempotent
        self.assertEqual(self.states(), [EffectState.CONFIRMED, EffectState.CONFIRMED])

    def test_definite_refusal_ends_the_grant_without_retry(self):
        self.auto.arm(1, ["manual"])
        self.sender.failure = TelegramError(False, "rejected")
        self.inbox.items += [item("um"), item("dois")]
        self.step()
        self.assertEqual(self.sender.texts, ["Título\nTexto"])
        self.assertEqual(self.states(), [EffectState.FAILED, EffectState.CONFIRMED])
        self.assertIs(self.recorded[0][1].evidence["execution_skipped"], True)
        self.assertEqual(self.auto.status()["state"], "stopped")
        for _ in range(3):
            self.step()
        self.assertEqual(len(self.sender.texts), 1)

    def test_uncertain_result_ends_the_grant_and_never_repeats(self):
        for failure in (TelegramError(True), RuntimeError("rede")):
            self.sender.texts.clear()
            self.recorded.clear()
            self.sender.failure = failure
            self.inbox.items = [item("antigo")]
            self.auto.arm(1, ["manual"])
            self.inbox.items.append(item("novo"))
            self.step()
            self.assertEqual(self.states()[0], EffectState.UNCERTAIN)
            self.assertEqual(self.auto.status()["state"], "uncertain")
            for _ in range(3):
                self.step()
            self.assertEqual(len(self.sender.texts), 1)
        self.sender.failure = None
        self.sender.texts.clear()
        # A malformed receipt (no message id) is uncertain, not an exception from the sender.
        malformed = TelegramAuto(self.inbox, lambda text: {"ok": True}, clock=lambda: self.now[0])
        malformed.arm(1, ["manual"])
        self.inbox.items.append(item("outro"))
        self.advance(31)
        malformed.tick()
        malformed._thread.join(5)
        received = []
        malformed.drain_audit(lambda summary, receipt: received.append(receipt))
        self.assertEqual(received[0].state, EffectState.UNCERTAIN)

    def test_unreadable_inbox_stops_after_three_failures_and_sends_nothing(self):
        self.auto.arm(1, ["manual"])
        self.inbox.failure = ValueError("arquivo inválido")
        for _ in range(2):
            self.step()
        self.assertTrue(self.auto.status()["armed"])
        self.step()
        self.assertFalse(self.auto.status()["armed"])
        self.assertEqual(self.states(), [EffectState.FAILED])
        self.assertEqual(self.sender.texts, [])
        self.inbox.failure = None
        with self.assertRaises(ValueError):
            TelegramAuto(self.inbox, self.sender).arm(1, [])
        self.inbox.failure = OSError("x")
        with self.assertRaises(OSError):
            self.auto.arm(1, ["manual"])

    def test_stop_during_a_send_keeps_its_receipt_and_blocks_more(self):
        self.auto.arm(1, ["manual"])
        self.inbox.items += [item("um"), item("dois")]
        self.sender.gate = threading.Event()
        self.advance(31)
        self.auto.tick()
        self.assertTrue(self.auto.busy)
        with self.assertRaises(ValueError):
            self.auto.arm(1, ["manual"])
        self.auto.stop()
        self.sender.gate.set()
        self.auto._thread.join(5)
        self.drain()
        self.assertEqual(self.states(), [EffectState.CONFIRMED, EffectState.CONFIRMED])
        self.assertEqual(self.recorded[1][1].evidence["kind"], "auto_send")
        for _ in range(3):
            self.step()
        self.assertEqual(len(self.sender.texts), 1)

    def test_receipts_and_audit_never_carry_the_message_text(self):
        self.auto.arm(1, ["manual"])
        self.inbox.items.append(item("segredo", title="Senha do cofre", body="12345"))
        self.step()
        audit = json.dumps([(summary, receipt.message, dict(receipt.evidence)) for summary, receipt in self.recorded])
        self.assertNotIn("Senha", audit)
        self.assertNotIn("12345", audit)
        self.assertEqual(self.recorded[0][0], "Telegram automático")
        self.assertIs(self.recorded[0][1].evidence["state_verified"], True)
        self.auto.close()
        self.inbox.items.append(item("depois"))
        self.step()
        self.assertEqual(len(self.sender.texts), 1)
        with self.assertRaises(ValueError):
            self.auto.arm(1, ["manual"])


class FlowBase(OfflineCase):
    def setUp(self):
        super().setUp()
        self.registry = CapabilityRegistry()
        self.registry.publish(CapabilityStatus("telegram", CapabilityState.READY))
        self.now = [START]
        self.hub = ProductivityHub(self.root, LocalTaskExecutor(self.root / "tasks"))
        self.calls = []
        self.connected = False
        self.telegram = Telegram(
            self.root,
            self.registry,
            self.hub,
            worker=self.worker,
            clock=lambda: self.now[0],
        )

    def worker(self, value):
        self.calls.append(dict(value))
        if value["action"] == "save":
            self.connected = True
        if value["action"] == "forget":
            self.connected = False
        if value["action"] == "send":
            return {"ok": True, "message_id": len(self.calls), "chat": "…4321"}
        return {"ok": True, "connected": self.connected, "chat": "…4321" if self.connected else ""}

    def apply(self, review):
        return self.telegram(
            proposal("telegram", "apply", {key: review[key] for key in ("request_id", "payload_hash")})
        )

    def authorize(self, hours=24, kinds=("manual",)):
        return self.apply(self.telegram.prepare("authorize", {"hours": hours, "kinds": list(kinds)}))

    def connect(self):
        return self.apply(self.telegram.prepare("connect", {"token": TOKEN, "chat_id": CHAT}))

    def add_item(self, title, body=""):
        receipt = self.hub(proposal("productivity", "inbox_add", {"title": title, "body": body}))
        self.assertEqual(receipt.state, EffectState.CONFIRMED)

    def tick(self):
        self.now[0] += 31
        self.telegram.auto.tick()
        if self.telegram.auto._thread is not None:
            self.telegram.auto._thread.join(5)


class TelegramFlowTests(FlowBase):
    def test_authorization_needs_a_connected_bot_a_review_and_a_confirmation(self):
        with self.assertRaises(ValueError):
            self.telegram.prepare("authorize", {"hours": 24, "kinds": ["manual"]})
        self.connect()
        for payload in ({"hours": 99, "kinds": ["manual"]}, {"hours": 4, "kinds": []}, {"hours": 4}):
            with self.assertRaises(ValueError):
                self.telegram.prepare("authorize", payload)
        review = self.telegram.prepare("authorize", {"hours": 4, "kinds": ["task", "manual"]})
        self.assertIn("NOVA", review["preview"]["effect"])
        self.assertIn("nunca são enviadas", review["preview"]["effect"])
        self.assertEqual(review["preview"]["kinds"], ["manual", "task"])
        self.assertFalse(self.telegram.status()["auto"]["armed"])
        receipt = self.apply(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertIn("nenhuma mensagem foi enviada agora", receipt.message)
        self.assertTrue(self.telegram.status()["auto"]["armed"])
        self.assertEqual(self.apply(review).state, EffectState.FAILED)
        self.assertEqual([call["action"] for call in self.calls], ["save"])

    def test_briefing_authorization_is_reviewed_with_its_time_and_zone(self):
        self.connect()
        for payload in (
            {"hours": 4, "kinds": [], "briefing_at": "08:30"},
            {"hours": 4, "kinds": [], "briefing_at": "25:00", "time_zone": "UTC"},
            {"hours": 4, "kinds": [], "time_zone": "UTC"},
            {"hours": 4, "kinds": []},
        ):
            with self.assertRaises(ValueError, msg=payload):
                self.telegram.prepare("authorize", payload)
        review = self.telegram.prepare(
            "authorize", {"hours": 24, "kinds": [], "briefing_at": "08:30", "time_zone": "UTC"}
        )
        self.assertEqual((review["preview"]["briefing_at"], review["preview"]["time_zone"]), ("08:30", "UTC"))
        self.assertIn("resumo do dia", review["preview"]["effect"])
        self.assertIn("30 minutos", review["preview"]["effect"])
        self.assertNotIn("NOVA", review["preview"]["effect"])
        receipt = self.apply(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertIn("o resumo do dia às 08:30 (UTC)", receipt.message)
        self.assertEqual(self.telegram.status()["auto"]["briefing"]["state"], "pending")
        self.tick()  # before the time: nothing is sent
        self.assertEqual([call["action"] for call in self.calls], ["save"])

    def test_real_inbox_items_created_after_the_grant_are_forwarded(self):
        self.connect()
        self.add_item("Já existia", "não deve sair")
        self.assertEqual(self.authorize().state, EffectState.CONFIRMED)
        self.add_item("Beber água", "em 20 minutos")
        self.tick()
        sent = [call["text"] for call in self.calls if call["action"] == "send"]
        self.assertEqual(sent, ["Beber água\nem 20 minutos"])
        self.assertEqual(self.telegram.status()["auto"]["sent"], 1)

    def test_connection_change_manual_operations_and_restore_end_the_grant(self):
        self.connect()
        self.assertEqual(self.telegram.status()["auto"]["state"], "idle")
        self.authorize()
        self.assertTrue(self.telegram.status()["auto"]["armed"])
        self.assertEqual(self.connect().state, EffectState.CONFIRMED)
        self.assertFalse(self.telegram.status()["auto"]["armed"])
        self.authorize()
        self.assertEqual(
            self.apply(self.telegram.prepare("disconnect", {})).state, EffectState.CONFIRMED
        )
        self.assertFalse(self.telegram.status()["auto"]["armed"])
        self.connect()
        self.authorize()
        self.telegram.reset()
        self.assertFalse(self.telegram.status()["auto"]["armed"])
        self.authorize()
        self.telegram.discard()  # leaving the panel must not revoke the grant
        self.assertTrue(self.telegram.status()["auto"]["armed"])
        self.assertEqual(self.telegram.auto_stop()["auto"]["state"], "stopped")

    def test_manual_operations_wait_while_an_automatic_send_runs(self):
        self.connect()
        self.authorize()
        gate = threading.Event()
        original = self.telegram._worker

        def slow(value):
            if value["action"] == "send":
                gate.wait(5)
            return original(value)

        self.telegram._worker = slow
        self.add_item("Novo")
        self.now[0] += 31
        self.telegram.auto.tick()
        self.assertTrue(self.telegram.auto.busy)
        review = self.telegram.prepare("send_test", {})
        receipt = self.apply(review)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIn("em andamento", receipt.message)
        with self.assertRaises(ValueError):
            self.telegram.check()
        gate.set()
        self.telegram.auto._thread.join(5)
        self.assertFalse(self.telegram.auto.busy)
        self.assertEqual(self.apply(self.telegram.prepare("send_test", {})).state, EffectState.CONFIRMED)


class TelegramAutoAPITests(FlowBase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        self.telegram = Telegram(
            self.root, self.registry, self.hub, worker=self.worker, auto_poll=0.05, auto_spacing=0
        )
        self.runtime = CoreRuntime(
            self.registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        self.runtime.register_executor("telegram", self.telegram)
        self.server = LocalApiServer(self.runtime, self.registry, telegram=self.telegram)
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None, project=None):
        project = self.root.name if project is None else project
        request = Request(
            self.server.url + path + ("" if payload is not None else f"?project_id={project}"),
            data=None if payload is None else json.dumps({"project_id": project, **payload}).encode(),
            headers={"Authorization": "Bearer " + self.server.token, "Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=3) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def confirm(self, payload):
        status, review = self.request("/v1/telegram/preview", payload)
        self.assertEqual(status, 200, review)
        status, approval = self.request(
            "/v1/telegram/proposals",
            {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
        )
        self.assertEqual(status, 201, approval)
        return self.request(
            f"/v1/note-proposals/{approval['approval_id']}/confirm", {"token": approval["token"]}
        )

    def test_grant_through_the_api_forwards_and_audits_without_the_text(self):
        status, state = self.request(
            "/v1/telegram/preview", {"action": "authorize", "hours": 1, "kinds": ["manual"]}
        )
        self.assertEqual(status, 422)
        self.assertIn("Conecte o bot", state["message"])
        self.assertEqual(
            self.confirm({"action": "connect", "token": TOKEN, "chat_id": CHAT})[1]["state"],
            "confirmed",
        )
        self.add_item("Já existia", "não deve sair")
        status, receipt = self.confirm({"action": "authorize", "hours": 1, "kinds": ["manual"]})
        self.assertEqual((status, receipt["state"]), (200, "confirmed"))
        self.assertTrue(self.request("/v1/telegram")[1]["auto"]["armed"])
        self.add_item("Reunião", "às 15h, sala 2")
        deadline, activity = time.monotonic() + 10, ""
        while time.monotonic() < deadline:
            activity = json.dumps(
                [asdict(entry) for entry in self.runtime.recent_activity(100)],
                default=str,
                ensure_ascii=False,
            )
            if "Pendência nova enviada" in activity:
                break
            time.sleep(0.05)
        sent = [call["text"] for call in self.calls if call["action"] == "send"]
        self.assertEqual(sent, ["Reunião\nàs 15h, sala 2"])
        self.assertIn("Pendência nova enviada", activity)
        for secret in ("Reunião", "sala 2", "Já existia", TOKEN, CHAT):
            self.assertNotIn(secret, activity)
        self.assertEqual(self.request("/v1/telegram/auto-stop", {})[1]["auto"]["state"], "stopped")
        self.assertEqual(self.request("/v1/telegram/auto-stop", {}, project="outro")[0], 409)
