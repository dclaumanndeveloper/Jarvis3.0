"""Phase 8: one read-only execution history, and panel actions that join the undo list."""

import json
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core import execution_history
from jarvis_core.agenda import LocalAgenda, wall_stamp
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.conversation_commands import ConversationCommands
from jarvis_core.local_api import LocalApiServer
from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.productivity import ProductivityHub
from jarvis_core.receipts import EffectState, ExecutionReceipt
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import HistoryRow, InMemoryRuntimeStore, SQLiteRuntimeStore
from jarvis_core.tasks import LocalTaskExecutor
from jarvis_core.turns import ActionProposal
from regression_helpers import OfflineCase

UTC = execution_history.zone("UTC")
NOW = datetime(2030, 1, 10, 12, 0, tzinfo=timezone.utc)
VERIFIED = {"state_verified": True}


def row(capability, action, state="confirmed", *, minutes=5, evidence=None, summary="",
        message="Feito."):
    if evidence is None:
        evidence = VERIFIED if state == "confirmed" else {}
    return HistoryRow(
        f"r{capability}{action}{minutes}",
        (NOW - timedelta(minutes=minutes)).isoformat(),
        state,
        message,
        evidence,
        capability,
        action,
        None if capability is None else "consumed",
        summary,
    )


def report(rows, days=7, **kwargs):
    return execution_history.report(rows, NOW, days, UTC, **kwargs)


class ReportTests(OfflineCase):
    def test_origins_labels_and_inner_command_action(self):
        inner = {**VERIFIED, "command_capability": "notes", "command_action": "create"}
        rows = (
            row("commands", "apply", evidence=inner),
            row("tasks", "complete", minutes=6),
            row(None, None, minutes=7, summary="Agenda: lembrete entregue"),
        )
        result = report(rows)
        entries = result["entries"]
        origins = [item["origin"] for item in entries]
        self.assertEqual(origins, ["conversation", "panel", "automatic"])
        self.assertEqual(entries[0]["action"], "Criar nota")
        self.assertEqual(entries[0]["key"], "notes:create")
        self.assertEqual(entries[1]["action"], "Concluir tarefa")
        self.assertEqual(entries[2]["action"], "Agenda: lembrete entregue")
        self.assertEqual(entries[0]["local_time"], "10/01/2030 11:55")
        self.assertEqual(result["counts"]["confirmed"], 3)

    def test_skipped_attempts_are_hidden_unless_asked_and_filters_apply(self):
        rows = (
            row("notes", "create", "failed", evidence={"execution_skipped": True},
                message="Proposta descartada; nenhuma ação executada."),
            row("media", "set_mute", "uncertain", minutes=8, message="Executor interrompido."),
            row("notes", "delete", minutes=9),
        )
        self.assertEqual(len(report(rows)["entries"]), 2)
        everything = report(rows, include_skipped=True)["entries"]
        self.assertEqual(len(everything), 3)
        self.assertFalse(everything[0]["executed"])
        uncertain = report(rows, state="uncertain")["entries"]
        self.assertEqual([item["key"] for item in uncertain], ["media:set_mute"])
        self.assertIn("confira", uncertain[0]["state_label"])
        self.assertEqual(report(rows, origin="automatic")["entries"], [])

    def test_window_limit_and_truncation(self):
        recent = tuple(row("notes", "create", minutes=index) for index in range(1, 6))
        rows = recent + (row("notes", "create", minutes=60 * 24 * 3),)
        result = report(rows, days=1, limit=2)
        self.assertEqual(len(result["entries"]), 2)
        self.assertEqual(result["window"]["total"], 5)
        self.assertTrue(result["truncated"])

    def test_invalid_filters_are_refused(self):
        for kwargs in (
            {"days": 0}, {"days": 91}, {"days": True}, {"state": "done"}, {"origin": "web"},
            {"include_skipped": 1}, {"limit": 0}, {"limit": 201},
        ):
            arguments = {
                "days": 7, "state": "all", "origin": "all", "include_skipped": False, "limit": 10,
                **kwargs,
            }
            with self.subTest(kwargs=kwargs), self.assertRaises(execution_history.HistoryError):
                execution_history.validate(**arguments)
        with self.assertRaises(execution_history.HistoryError):
            execution_history.zone("Mars/Base")

    def test_control_characters_and_long_messages_are_cleaned(self):
        message = report((row("notes", "create", message="linha\nnova\x00" + "x" * 400),))
        text = message["entries"][0]["message"]
        self.assertNotIn("\n", text)
        self.assertNotIn("\x00", text)
        self.assertLessEqual(len(text), 200)


class Recorder:
    def __call__(self, proposal):
        return ExecutionReceipt(EffectState.CONFIRMED, "Nota local salva.", VERIFIED)


class RuntimeHistoryTests(OfflineCase):
    def runtime(self, store):
        registry = CapabilityRegistry()
        registry.publish(CapabilityStatus("notes", CapabilityState.READY))
        runtime = CoreRuntime(registry, store=store)
        runtime.register_executor("notes", Recorder())
        return runtime

    def exercise(self, store):
        runtime = self.runtime(store)
        secret = ActionProposal("notes", "create", {"content": "segredo do diário"}, "Salvar nota.")
        turn = runtime.receive("Criar nota local: segredo do diário")
        runtime.confirm_and_execute(runtime.request_approval(turn.id, secret))
        draft = ActionProposal("notes", "create", {"content": "rascunho"}, "Salvar nota.")
        discarded = runtime.receive("Criar nota local: rascunho")
        runtime.cancel_request(runtime.request_approval(discarded.id, draft))
        runtime.record_scheduled_effect(
            "Rotina automática: revisar · 2030-01-10",
            ExecutionReceipt(EffectState.CONFIRMED, "Tarefa criada.", VERIFIED),
        )
        return runtime

    def test_sqlite_and_memory_stores_give_the_same_history_without_typed_text(self):
        for store in (SQLiteRuntimeStore(self.root / "runtime.sqlite3"), InMemoryRuntimeStore()):
            with self.subTest(store=type(store).__name__):
                runtime = self.exercise(store)
                entries = runtime.execution_history(1, "America/Sao_Paulo")["entries"]
                self.assertEqual([item["origin"] for item in entries], ["automatic", "panel"])
                self.assertEqual(entries[0]["action"], "Rotina automática: revisar · 2030-01-10")
                everything = runtime.execution_history(1, "UTC", include_skipped=True)
                self.assertEqual(len(everything["entries"]), 3)
                text = json.dumps(everything, ensure_ascii=False)
                self.assertNotIn("segredo", text)
                self.assertNotIn("rascunho", text)

    def test_history_is_read_only(self):
        store = SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        runtime = self.exercise(store)
        before = store.execution_history("2000-01-01", 500)
        runtime.execution_history(7, "UTC")
        runtime.execution_history(7, "UTC", state="failed", include_skipped=True)
        self.assertEqual(store.execution_history("2000-01-01", 500), before)

    def test_invalid_requests_raise_before_reading(self):
        runtime = self.runtime(InMemoryRuntimeStore())
        with self.assertRaises(ValueError):
            runtime.execution_history(7, "UTC", state="everything")
        with self.assertRaises(ValueError):
            runtime.execution_history(7, "Nowhere/Zone")


class HistoryAndPanelUndoAPITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        registry = CapabilityRegistry()
        for name in ("notes", "tasks", "agenda", "commands"):
            registry.publish(CapabilityStatus(name, CapabilityState.READY))
        self.notes = LocalNoteExecutor(self.root / "notes")
        self.tasks = LocalTaskExecutor(self.root / "tasks")
        self.agenda = LocalAgenda(
            self.root,
            ProductivityHub(self.root, self.tasks),
            clock=lambda: wall_stamp("2030-01-02T01:00", "UTC"),
        )
        self.store = SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        self.runtime = CoreRuntime(registry, store=self.store)
        self.commands = ConversationCommands(
            self.root, registry, self.notes, self.tasks, self.agenda, clock=self.agenda.clock,
            history=lambda days, zone: self.runtime.execution_history(days, zone),
        )
        self.runtime.register_executor("commands", self.commands)
        self.runtime.register_executor("notes", self.notes)
        self.runtime.register_executor("tasks", self.tasks)
        self.server = LocalApiServer(
            self.runtime, registry, notes=self.notes, tasks=self.tasks, agenda=self.agenda,
            commands=self.commands, backups=LocalBackupService(self.root),
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def request(self, path, payload=None):
        scoped = path == "/v1/turns" or path.startswith("/v1/conversation-commands/")
        if payload is not None and scoped:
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

    def panel(self, path, payload):
        status, approval = self.request(path, payload)
        self.assertEqual(status, 201, approval)
        confirm = f"{path}/{approval['approval_id']}/confirm"
        status, receipt = self.request(confirm, {"token": approval["token"]})
        self.assertEqual(status, 200, receipt)
        return receipt

    def turn(self, text):
        payload = {"text": text, "time_zone": "America/Sao_Paulo"}
        status, result = self.request("/v1/turns", payload)
        self.assertEqual(status, 201, result)
        return result

    def say(self, text):
        return self.turn(text)["response"]["content"]

    def confirm(self, result):
        approval = result["command"]["approval"]
        path = f"/v1/conversation-commands/{approval['approval_id']}/confirm"
        return self.request(path, {"token": approval["token"]})

    def undo_list(self):
        return self.request("/v1/undo")[1]["entries"]

    @staticmethod
    def preview(result):
        preview = result["command"]["preview"]
        return preview["capability"], preview["action"]

    def test_panel_actions_join_the_undo_list_and_undo_stays_a_reviewed_proposal(self):
        self.assertEqual(self.undo_list(), [])
        self.panel("/v1/note-proposals", {"content": "ideia do painel"})
        entries = self.undo_list()
        self.assertEqual([item["origin"] for item in entries], ["panel"])
        self.assertIn("excluir a nota", entries[0]["label"].casefold())
        self.assertNotIn("ideia do painel", json.dumps(entries, ensure_ascii=False))
        self.assertIn("pelo painel", self.say("o que posso desfazer"))
        undo = self.turn("desfazer")
        self.assertEqual(undo["routing"], "proposal")
        self.assertEqual(self.preview(undo), ("notes", "delete"))
        self.assertEqual(len(self.notes.list()), 1, "preparing the undo changes nothing")
        self.assertEqual(self.confirm(undo)[1]["state"], "confirmed")
        self.assertEqual(self.notes.list(), ())

    def test_panel_deletion_is_undone_by_recreating_and_completion_by_reopening(self):
        content = {"content": "apagar e voltar"}
        note = self.notes(ActionProposal("notes", "create", content, "Nota."))
        self.panel("/v1/note-deletions", {"note_id": note.evidence["note_id"]})
        task = self.tasks(
            ActionProposal("tasks", "create", {"title": "revisar", "due_date": None}, "Tarefa.")
        )
        self.panel("/v1/task-completions", {"task_id": task.evidence["task_id"]})
        self.assertEqual(len(self.undo_list()), 2)
        reopen = self.turn("desfazer")
        self.assertEqual(self.preview(reopen), ("tasks", "reopen"))
        self.assertEqual(self.confirm(reopen)[1]["state"], "confirmed")
        recreate = self.turn("desfazer")
        self.assertEqual(self.preview(recreate), ("notes", "create"))
        self.assertEqual(self.confirm(recreate)[1]["state"], "confirmed")
        contents = [self.notes.read(item["id"]) for item in self.notes.list()]
        self.assertEqual(contents, ["apagar e voltar"])
        self.assertEqual(self.tasks.list()[0]["status"], "open")

    def test_other_panel_task_changes_clear_the_list_instead_of_being_skipped(self):
        self.panel("/v1/note-proposals", {"content": "antes"})
        task = self.tasks(
            ActionProposal("tasks", "create", {"title": "editar", "due_date": None}, "Tarefa.")
        )
        update = {"task_id": task.evidence["task_id"], "title": "editada", "due_date": None}
        self.panel("/v1/task-updates", update)
        self.assertEqual(self.undo_list(), [])
        self.assertIn("Não há ação recente", self.say("desfazer"))

    def test_history_route_lists_conversation_and_panel_actions(self):
        self.panel("/v1/note-proposals", {"content": "pelo painel"})
        self.assertEqual(self.confirm(self.turn("anote pela conversa"))[1]["state"], "confirmed")
        status, result = self.request("/v1/history?days=1&zone=America/Sao_Paulo")
        self.assertEqual(status, 200, result)
        origins = [item["origin"] for item in result["entries"]]
        self.assertEqual(origins, ["conversation", "panel"])
        self.assertEqual({item["key"] for item in result["entries"]}, {"notes:create"})
        text = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("pelo painel", text)
        self.assertNotIn("pela conversa", text)
        panel_only = self.request("/v1/history?days=1&origin=panel")[1]
        self.assertEqual(panel_only["window"]["total"], 1)
        for query in (
            "days=0", "state=x", "origin=x", "include_skipped=yes", "limit=999", "zone=Mars/X",
            "days=abc",
        ):
            with self.subTest(query=query):
                self.assertEqual(self.request("/v1/history?" + query)[0], 422)
        conversation = self.turn("histórico de execução")
        self.assertEqual(conversation["routing"], "query")
        self.assertIn("Criar nota", conversation["response"]["content"])
