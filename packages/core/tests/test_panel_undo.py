"""Phase 15: confirmed actions of the Agenda, Rotinas, Memória and Reuniões panels can be undone.

Undoing is always a new reviewed proposal prepared by ``desfazer`` in Conversa; these tests
check that nothing is reversed before that proposal is confirmed, and that an action without a
faithful inverse clears the list instead of being skipped over.
"""

import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.agenda import LocalAgenda, wall_stamp
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.conversation_commands import ConversationCommands
from jarvis_core.local_api import LocalApiServer
from jarvis_core.meetings import Meetings
from jarvis_core.memory import LocalMemoryIndex
from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.productivity import ProductivityHub
from jarvis_core.receipts import EffectState
from jarvis_core.routines import LocalRoutineExecutor
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from jarvis_core.tasks import LocalTaskExecutor
from jarvis_core.turns import ActionProposal
from regression_helpers import OfflineCase, proposal

ZONE = "America/Sao_Paulo"
NOTHING = "Não há ação recente"
SPEC = {
    "message": "Dentista",
    "local": "2030-01-05T10:00",
    "zone": "UTC",
    "fold": 0,
    "weekdays": [],
}


class PanelUndoCase(OfflineCase):
    def setUp(self):
        super().setUp()
        self.registry = CapabilityRegistry()
        for name in ("notes", "tasks", "agenda", "commands", "routines", "memory", "meetings"):
            self.registry.publish(CapabilityStatus(name, CapabilityState.READY))
        self.now = [wall_stamp("2030-01-02T01:00", "UTC")]
        self.notes = LocalNoteExecutor(self.root / "notes")
        self.tasks = LocalTaskExecutor(self.root / "tasks")
        self.agenda = LocalAgenda(
            self.root, ProductivityHub(self.root, self.tasks), clock=lambda: self.now[0]
        )
        self.routines = LocalRoutineExecutor(self.root / "routines")
        self.memory = LocalMemoryIndex(self.root / "memory.sqlite3")
        self.meetings = Meetings(self.root / "meetings", None)
        self.commands = ConversationCommands(
            self.root,
            self.registry,
            self.notes,
            self.tasks,
            self.agenda,
            clock=lambda: self.now[0],
            panel_routines=self.routines,
            memory=self.memory,
            meetings=self.meetings,
        )

    def panel(self, executor, action_proposal):
        """What the local API does around a panel confirmation."""
        snapshot = self.commands.panel_snapshot(action_proposal)
        receipt = executor(action_proposal)
        self.commands.record_panel_change(action_proposal, receipt, snapshot)
        return receipt

    def agenda_panel(self, action, parameters):
        review = self.agenda.prepare(action, parameters)
        sealed = {key: review[key] for key in ("draft_id", "draft_hash")}
        receipt = self.panel(self.agenda, proposal("agenda", "apply", sealed))
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        return receipt

    def item(self):
        (item,) = self.agenda.snapshot()["items"]
        return item

    def undo(self):
        return self.commands.prepare("desfazer", ZONE)

    def apply(self, outcome):
        self.assertEqual(outcome["routing"], "proposal", outcome)
        review = outcome["review"]
        return self.commands(
            proposal(
                "commands",
                "apply",
                {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
            )
        )


class AgendaPanelTests(PanelUndoCase):
    def create(self):
        self.agenda_panel("create", {"spec": SPEC})
        return self.item()

    def test_a_created_appointment_is_undone_by_a_reviewed_cancellation(self):
        item = self.create()
        self.assertEqual(self.commands.undo_entries()[0]["origin"], "panel")
        outcome = self.undo()
        self.assertEqual(outcome["review"]["data"]["operation"], "cancel")
        self.assertEqual(self.item()["status"], "scheduled", "the review changes nothing")
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertEqual(self.item()["status"], "cancelled")
        self.assertEqual(self.item()["id"], item["id"])

    def test_a_cancellation_is_undone_by_reactivating_on_the_previous_date(self):
        item = self.create()
        self.agenda_panel("cancel", {"id": item["id"], "revision": item["revision"]})
        self.assertIn("reativar", self.commands.undo_entries()[0]["label"].casefold())
        outcome = self.undo()
        self.assertEqual(outcome["review"]["data"]["operation"], "reschedule")
        self.assertEqual(self.item()["status"], "cancelled")
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        restored = self.item()
        self.assertEqual((restored["status"], restored["due"]), ("scheduled", item["due"]))

    def test_a_reschedule_and_a_postponement_go_back_to_the_previous_date(self):
        item = self.create()
        moved = {**SPEC, "local": "2030-01-09T15:30"}
        self.agenda_panel(
            "reschedule", {"id": item["id"], "revision": item["revision"], "spec": moved}
        )
        self.assertNotEqual(self.item()["due"], item["due"])
        self.assertEqual(self.apply(self.undo()).state, EffectState.CONFIRMED)
        self.assertEqual(self.item()["due"], item["due"])
        current = self.item()
        self.agenda_panel(
            "postpone", {"id": current["id"], "revision": current["revision"], "seconds": 3600}
        )
        self.assertEqual(self.apply(self.undo()).state, EffectState.CONFIRMED)
        self.assertEqual(self.item()["due"], item["due"])

    def test_a_changed_appointment_or_a_past_date_is_not_undone(self):
        item = self.create()
        self.agenda_panel("cancel", {"id": item["id"], "revision": item["revision"]})
        self.now[0] = wall_stamp("2030-01-06T00:00", "UTC")  # the previous date has passed
        outcome = self.undo()
        self.assertEqual(outcome["routing"], "clarification")
        self.assertEqual(self.item()["status"], "cancelled")

    def test_removing_clears_the_list_instead_of_being_skipped(self):
        item = self.create()
        self.agenda_panel("cancel", {"id": item["id"], "revision": item["revision"]})
        current = self.item()
        self.agenda_panel("remove", {"id": current["id"], "revision": current["revision"]})
        self.assertEqual(self.commands.undo_entries(), [])
        self.assertIn(NOTHING, self.undo()["message"])


class RoutinePanelTests(PanelUndoCase):
    def test_a_created_routine_is_deleted_and_a_deleted_one_recreated(self):
        receipt = self.panel(
            self.routines,
            proposal("routines", "create", {"title": "Revisar caixa", "frequency": "weekly"}),
        )
        routine_id = receipt.evidence["routine_id"]
        outcome = self.undo()
        self.assertEqual(
            (outcome["review"]["capability"], outcome["review"]["action"]), ("routines", "delete")
        )
        self.assertIsNotNone(self.routines.get(routine_id), "the review changes nothing")
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertEqual(self.routines.list(), ())
        created = self.routines(
            ActionProposal(
                "routines", "create", {"title": "Pagar contas", "frequency": "monthly"}, "x"
            )
        )
        self.panel(
            self.routines,
            proposal("routines", "delete", {"routine_id": created.evidence["routine_id"]}),
        )
        self.assertEqual(self.routines.list(), ())
        outcome = self.undo()
        self.assertIn("novo identificador", outcome["review"]["data"]["undo"])
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        (restored,) = self.routines.list()
        self.assertEqual((restored["title"], restored["frequency"]), ("Pagar contas", "monthly"))
        self.assertNotEqual(restored["id"], created.evidence["routine_id"])

    def test_scheduling_clears_the_list(self):
        receipt = self.panel(
            self.routines,
            proposal("routines", "create", {"title": "Revisar", "frequency": "weekly"}),
        )
        self.panel(
            self.routines,
            proposal(
                "routines",
                "schedule",
                {
                    "routine_id": receipt.evidence["routine_id"],
                    "start_date": "2030-01-03",
                    "enabled": True,
                },
            ),
        )
        self.assertEqual(self.commands.undo_entries(), [])

    def test_a_routine_changed_after_creation_is_not_deleted(self):
        receipt = self.panel(
            self.routines,
            proposal("routines", "create", {"title": "Revisar", "frequency": "weekly"}),
        )
        path = self.root / "routines" / (receipt.evidence["routine_id"] + ".json")
        data = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**data, "title": "Outra"}), encoding="utf-8")
        self.assertEqual(self.undo()["routing"], "clarification")
        self.assertIsNotNone(self.routines.get(receipt.evidence["routine_id"]))


class MeetingPanelTests(PanelUndoCase):
    def save(self):
        receipt = self.panel(
            self.meetings,
            proposal("meetings", "save", {"title": "Planejamento", "transcript": "A: oi\nB: olá"}),
        )
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        return receipt.evidence["meeting_id"]

    def test_a_saved_meeting_is_removed_only_if_unchanged(self):
        meeting_id = self.save()
        outcome = self.undo()
        self.assertEqual(
            (outcome["review"]["capability"], outcome["review"]["action"]), ("meetings", "remove")
        )
        self.assertEqual(outcome["review"]["data"]["title"], "Planejamento")
        self.assertTrue((self.root / "meetings" / f"{meeting_id}.json").exists())
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertFalse((self.root / "meetings" / f"{meeting_id}.json").exists())

    def test_a_meeting_changed_after_saving_is_kept(self):
        meeting_id = self.save()
        item = self.meetings.get(meeting_id)
        self.meetings.write({**item, "draft": "ata gerada"})
        self.assertEqual(self.undo()["routing"], "clarification")
        self.assertTrue((self.root / "meetings" / f"{meeting_id}.json").exists())

    def test_a_relabel_goes_back_to_the_previous_labels(self):
        meeting_id = self.save()
        item = self.meetings.get(meeting_id)
        summary, parameters = self.meetings.prepare_proposal(
            "relabel", {"meeting_id": meeting_id, "speaker_labels": {"Locutor 1": "Ana"}}
        )
        self.panel(self.meetings, proposal("meetings", "relabel", parameters))
        self.assertEqual(self.meetings.get(meeting_id)["speaker_labels"], {"Locutor 1": "Ana"})
        outcome = self.undo()
        self.assertEqual(outcome["review"]["data"]["speaker_labels"], {})
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertNotIn("speaker_labels", self.meetings.get(meeting_id))
        self.assertEqual(self.meetings.get(meeting_id)["transcript"], item["transcript"])

    def test_the_remove_action_refuses_a_stale_digest(self):
        meeting_id = self.save()
        receipt = self.meetings(
            proposal("meetings", "remove", {"meeting_id": meeting_id, "meeting_digest": "0" * 64})
        )
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertTrue((self.root / "meetings" / f"{meeting_id}.json").exists())


class MemoryPanelTests(PanelUndoCase):
    def test_an_exclusion_is_undone_by_including_the_entry_again(self):
        note = self.notes(
            ActionProposal("notes", "create", {"content": "lembrar da senha do wifi"}, "x")
        )
        self.memory.refresh(self.notes, self.tasks, [])
        entry_id = f"note:{note.evidence['note_id']}"
        self.assertTrue(self.memory.exclude(entry_id))
        self.commands.record_memory_exclusion(entry_id)
        (entry,) = self.commands.undo_entries()
        self.assertNotIn("wifi", json.dumps(entry, ensure_ascii=False))
        outcome = self.undo()
        self.assertEqual(
            (outcome["review"]["capability"], outcome["review"]["action"]),
            ("memory_exclusions", "include"),
        )
        self.assertIn(entry_id, self.memory.excluded(), "the review changes nothing")
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertNotIn(entry_id, self.memory.excluded())

    def test_an_entry_already_included_again_fails_without_effect(self):
        note = self.notes(ActionProposal("notes", "create", {"content": "algo"}, "x"))
        self.memory.refresh(self.notes, self.tasks, [])
        entry_id = f"note:{note.evidence['note_id']}"
        self.assertTrue(self.memory.exclude(entry_id))
        self.commands.record_memory_exclusion(entry_id)
        outcome = self.undo()
        self.memory.include(entry_id)
        self.assertEqual(self.apply(outcome).state, EffectState.FAILED)


class PanelUndoAPITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        registry = CapabilityRegistry()
        for name in ("notes", "tasks", "agenda", "commands", "memory", "routines", "meetings"):
            registry.publish(CapabilityStatus(name, CapabilityState.READY))
        self.notes = LocalNoteExecutor(self.root / "notes")
        self.tasks = LocalTaskExecutor(self.root / "tasks")
        self.agenda = LocalAgenda(
            self.root,
            ProductivityHub(self.root, self.tasks),
            clock=lambda: wall_stamp("2030-01-02T01:00", "UTC"),
        )
        self.memory = LocalMemoryIndex(self.root / "memory.sqlite3")
        self.runtime = CoreRuntime(
            registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        self.commands = ConversationCommands(
            self.root,
            registry,
            self.notes,
            self.tasks,
            self.agenda,
            clock=self.agenda.clock,
            memory=self.memory,
        )
        for name, executor in (
            ("commands", self.commands),
            ("notes", self.notes),
            ("tasks", self.tasks),
            ("agenda", self.agenda),
        ):
            self.runtime.register_executor(name, executor)
        self.server = LocalApiServer(
            self.runtime,
            registry,
            notes=self.notes,
            tasks=self.tasks,
            agenda=self.agenda,
            memory=self.memory,
            commands=self.commands,
            backups=LocalBackupService(self.root),
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None):
        if payload is not None and (
            path == "/v1/turns" or path.startswith("/v1/conversation-commands/")
        ):
            payload = {"project_id": self.root.name, **payload}
        request = Request(
            self.server.url + path,
            data=None if payload is None else json.dumps(payload).encode(),
            headers={
                "Authorization": "Bearer " + self.server.token,
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(request, timeout=3) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_agenda_and_memory_panels_feed_the_list_and_undo_stays_reviewed(self):
        review = self.request(
            "/v1/agenda/preview", {"action": "create", "parameters": {"spec": SPEC}}
        )[1]
        status, approval = self.request(
            "/v1/agenda/proposals",
            {"draft_id": review["draft_id"], "draft_hash": review["draft_hash"]},
        )
        self.assertEqual(status, 201, approval)
        status, receipt = self.request(
            f"/v1/task-proposals/{approval['approval_id']}/confirm", {"token": approval["token"]}
        )
        self.assertEqual((status, receipt["state"]), (200, "confirmed"), receipt)
        note = self.notes(ActionProposal("notes", "create", {"content": "algo"}, "x"))
        self.memory.refresh(self.notes, self.tasks, [])
        status, exclusion = self.request(
            "/v1/memory-exclusion-proposals", {"entry_id": f"note:{note.evidence['note_id']}"}
        )
        self.assertEqual(status, 201, exclusion)
        status, _ = self.request(
            f"/v1/memory-exclusion-proposals/{exclusion['approval_id']}/confirm",
            {"token": exclusion["token"]},
        )
        self.assertEqual(status, 200)
        entries = self.request("/v1/undo")[1]["entries"]
        self.assertEqual([item["origin"] for item in entries], ["panel", "panel"])
        self.assertIn("índice de memória", entries[0]["label"])
        self.assertIn("compromisso", entries[1]["label"])
        undo = self.request("/v1/turns", {"text": "desfazer", "time_zone": ZONE})[1]
        self.assertEqual(undo["routing"], "proposal")
        self.assertEqual(undo["command"]["preview"]["capability"], "memory_exclusions")
        approval = undo["command"]["approval"]
        status, result = self.request(
            f"/v1/conversation-commands/{approval['approval_id']}/confirm",
            {"token": approval["token"]},
        )
        self.assertEqual(result["state"], "confirmed", result)
        self.assertEqual(self.memory.excluded(), ())
