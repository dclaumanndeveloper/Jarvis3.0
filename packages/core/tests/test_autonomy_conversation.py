"""Autonomia na Conversa: o que a política libera roda na hora, com recibo, auditoria e desfazer."""

import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.agenda import LocalAgenda, wall_stamp
from jarvis_core.autonomy import Autonomy
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.conversation_commands import ConversationCommands
from jarvis_core.local_api import LocalApiServer
from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.productivity import ProductivityHub
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from jarvis_core.tasks import LocalTaskExecutor
from regression_helpers import OfflineCase


class ConversationAutonomyTests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        registry = CapabilityRegistry()
        for name in ("notes", "tasks", "agenda", "commands"):
            registry.publish(CapabilityStatus(name, CapabilityState.READY))
        self.notes = LocalNoteExecutor(self.root / "notes")
        self.tasks = LocalTaskExecutor(self.root / "tasks")
        agenda = LocalAgenda(
            self.root,
            ProductivityHub(self.root, self.tasks),
            clock=lambda: wall_stamp("2030-01-02T01:00", "UTC"),
        )
        self.runtime = CoreRuntime(
            registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        self.commands = ConversationCommands(
            self.root, registry, self.notes, self.tasks, agenda, clock=agenda.clock
        )
        self.runtime.register_executor("commands", self.commands)
        self.autonomy = Autonomy(self.root / "profile")
        self.server = LocalApiServer(
            self.runtime,
            registry,
            notes=self.notes,
            tasks=self.tasks,
            agenda=agenda,
            commands=self.commands,
            backups=LocalBackupService(self.root),
            autonomy=self.autonomy,
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None):
        if payload is not None and path == "/v1/turns":
            payload = {"project_id": self.root.name, "time_zone": "UTC", **payload}
        request = Request(
            self.server.url + path,
            data=None if payload is None else json.dumps(payload).encode(),
            headers={
                "Authorization": "Bearer " + self.server.token,
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(request, timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def say(self, text):
        status, result = self.request("/v1/turns", {"text": text})
        self.assertEqual(status, 201, result)
        return result

    def note_contents(self):
        return [self.notes.read(item["id"]) for item in self.notes.list()]

    def test_level_one_runs_at_once_with_receipt_audit_and_history(self):
        result = self.say("anote comprar pão")
        self.assertIsNone(result["command"])
        autonomy = result["autonomy"]
        self.assertTrue(autonomy["auto"])
        self.assertEqual((autonomy["level"], autonomy["group"]), (1, "local"))
        self.assertEqual(autonomy["receipt"]["state"], "confirmed")
        self.assertTrue(autonomy["receipt"]["history_recorded"])
        self.assertIn("comprar pão", "".join(self.note_contents()))
        self.assertIn("sozinho", result["response"]["content"])
        # The permanent audit marks the run, and the history names it.
        status, history = self.request("/v1/history?days=1&zone=UTC&origin=autonomy")
        self.assertEqual(status, 200, history)
        self.assertEqual([item["origin"] for item in history["entries"]], ["autonomy"])
        self.assertEqual(history["entries"][0]["origin_label"], "Sozinho (autonomia)")
        ledger = self.autonomy.snapshot()["ledger"]
        self.assertEqual(
            [(item["capability"], item["action"]) for item in ledger], [("notes", "create")]
        )
        self.assertNotIn("comprar pão", json.dumps(ledger))

    def test_undo_of_an_autonomous_create_is_also_autonomous(self):
        self.say("anote lembrar do dentista")
        self.assertEqual(len(self.notes.list()), 1)
        result = self.say("desfazer")
        self.assertTrue(result["autonomy"]["auto"], result)
        self.assertEqual(result["autonomy"]["receipt"]["state"], "confirmed")
        self.assertEqual(self.notes.list(), ())

    def test_delete_without_undo_still_shows_the_card(self):
        self.say("anote apagar depois")
        note_id = self.notes.list()[0]["id"]
        result = self.say(f"exclua a nota {note_id[:8]}")
        self.assertIsNotNone(result["command"])
        self.assertEqual(
            (result["autonomy"]["auto"], result["autonomy"]["level"], result["autonomy"]["reason"]),
            (False, 3, "level_3"),
        )
        self.assertEqual(len(self.notes.list()), 1)

    def test_stop_brings_back_the_card_at_once(self):
        self.request("/v1/autonomy/stop", {})
        result = self.say("anote não executar sozinho")
        self.assertIsNotNone(result["command"])
        self.assertEqual(result["autonomy"]["reason"], "stopped")
        self.assertEqual(self.notes.list(), ())

    def test_hourly_cap_falls_back_to_the_card(self):
        self.request("/v1/autonomy/settings", {"caps": {"local": 1}})
        self.assertTrue(self.say("anote primeira")["autonomy"]["auto"])
        result = self.say("anote segunda")
        self.assertIsNotNone(result["command"])
        self.assertEqual(result["autonomy"]["reason"], "cap_reached")
        self.assertEqual(len(self.notes.list()), 1)

    def test_queries_and_clarifications_never_touch_the_policy(self):
        result = self.say("ajuda comandos")
        self.assertIsNone(result["command"])
        self.assertIsNone(result["autonomy"])
        self.assertEqual(self.autonomy.snapshot()["groups"][0]["used_last_hour"], 0)

    def test_without_a_policy_the_card_stays(self):
        self.server._autonomy = None
        result = self.say("anote ainda com cartão")
        self.assertIsNotNone(result["command"])
        self.assertIsNone(result["autonomy"])
        self.assertEqual(self.notes.list(), ())

    def test_text_from_outside_always_shows_the_card(self):
        status, result = self.request(
            "/v1/turns", {"text": "anote veio do telegram", "origin": "external"}
        )
        self.assertEqual(status, 201, result)
        self.assertIsNotNone(result["command"])
        self.assertEqual(
            (result["autonomy"]["auto"], result["autonomy"]["level"], result["autonomy"]["reason"]),
            (False, 3, "external_origin"),
        )
        self.assertEqual(self.notes.list(), ())
        # Even with every level 2 group on, outside text never runs alone.
        self.request("/v1/autonomy/settings", {"groups": {"computer": True, "plugins": True}})
        result = self.request("/v1/turns", {"text": "anote de novo", "origin": "external"})[1]
        self.assertFalse(result["autonomy"]["auto"])

    def test_unknown_origin_is_refused_before_anything(self):
        for origin in ("model", "", 1, None):
            status, result = self.request("/v1/turns", {"text": "anote nada", "origin": origin})
            self.assertEqual((status, result["error"]), (422, "invalid_turn"), origin)
        self.assertEqual(self.notes.list(), ())


class RuntimeAutonomyGuardTests(OfflineCase):
    def test_only_conversa_commands_can_carry_an_autonomy_mark(self):
        from jarvis_core.receipts import EffectState, ExecutionReceipt
        from jarvis_core.turns import ActionProposal

        registry = CapabilityRegistry()
        registry.publish(CapabilityStatus("notes", CapabilityState.READY))
        runtime = CoreRuntime(registry)
        ran = []

        def executor(proposal):
            ran.append(proposal.id)
            return ExecutionReceipt(EffectState.CONFIRMED, "ok", {"state_verified": True})

        runtime.register_executor("notes", executor)
        turn = runtime.receive("painel")
        request = runtime.request_approval(turn.id, ActionProposal("notes", "create", {}, "Nota."))
        mark = {"autonomy_level": 1, "autonomy_group": "local"}
        with self.assertRaises(ValueError):
            runtime.confirm_and_execute(request, autonomy=mark)
        self.assertEqual(ran, [])
        # The refused mark did not consume the approval: the click still works.
        self.assertEqual(runtime.confirm_and_execute(request).state, EffectState.CONFIRMED)
        self.assertEqual(len(ran), 1)
