import json
from unittest.mock import Mock, patch

from jarvis_core.agenda import LocalAgenda, wall_stamp
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.conversation_commands import ConversationCommands
from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.productivity import ProductivityHub
from jarvis_core.receipts import EffectState
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from jarvis_core.tasks import LocalTaskExecutor
from regression_helpers import OfflineCase, proposal


class ConversationCommandTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.registry = CapabilityRegistry()
        for name in ("notes", "tasks", "agenda", "commands"):
            self.registry.publish(CapabilityStatus(name, CapabilityState.READY))
        self.now = [wall_stamp("2030-01-02T01:00", "UTC")]
        self.notes, self.tasks = (
            LocalNoteExecutor(self.root / "notes"),
            LocalTaskExecutor(self.root / "tasks"),
        )
        self.agenda = LocalAgenda(
            self.root, ProductivityHub(self.root, self.tasks), clock=lambda: self.now[0]
        )
        self.commands = ConversationCommands(
            self.root, self.registry, self.notes, self.tasks, self.agenda, clock=lambda: self.now[0]
        )

    def prepare(self, text, zone="America/Sao_Paulo"):
        return self.commands.prepare(text, zone)

    def apply(self, outcome):
        review = outcome["review"]
        return self.commands(
            proposal(
                "commands",
                "apply",
                {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
            )
        )

    def test_recognition_is_anchored_and_never_scans_embedded_commands(self):
        for text in (
            "Jarvis, por favor crie uma tarefa estudar amanhã",
            "anote que tive uma ideia",
            "minhas tarefas",
            "minha agenda",
            "não " * 1500 + "crie uma tarefa teste",
            "sim",
        ):
            self.assertTrue(self.commands.recognizes(text), text)
        for text in (
            "Explique como criar uma tarefa",
            'Documento contém: "anote segredo"',
            "Crie um poema",
            "Na imagem aparece criar compromisso",
            None,
        ):
            self.assertFalse(self.commands.recognizes(text), text)

    def test_note_preview_has_no_write_and_is_immutable_one_use(self):
        self.assertEqual(self.prepare("anote queijo")["review"]["data"]["content"], "queijo")
        outcome = self.prepare("anote que Esta é minha ideia\ncrie uma tarefa secreta")
        self.assertEqual(outcome["routing"], "proposal")
        self.assertFalse((self.root / "notes").exists())
        outcome["review"]["data"]["content"] = "mutated display"
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertEqual(self.apply(outcome).state, EffectState.FAILED)
        self.assertIn("crie uma tarefa secreta", self.notes.read(self.notes.list()[0]["id"]))
        self.assertEqual(self.tasks.list(), ())

    def test_task_tomorrow_uses_selected_zone_not_server_date(self):
        review = self.prepare("Crie uma tarefa para estudar Rust amanhã.")["review"]
        self.assertEqual(review["data"]["title"], "estudar Rust")
        self.assertEqual(review["data"]["due_date"], "2030-01-02")
        utc = self.prepare("crie tarefa estudar Rust amanhã", "UTC")["review"]
        self.assertEqual(utc["data"]["due_date"], "2030-01-03")
        self.assertEqual(self.tasks.list(), ())

    def test_explicit_dates_relative_days_and_quoted_literal_titles(self):
        for text, title, due in (
            ("crie tarefa Ler para 2030-02-01", "Ler", "2030-02-01"),
            ("crie tarefa Ler até 01/02/2030", "Ler", "2030-02-01"),
            ("crie tarefa Ler em 3 dias", "Ler", "2030-01-04"),
            ('crie tarefa "Relatório de hoje"', "Relatório de hoje", None),
            ('crie tarefa "Revisar amanhã" para amanhã', "Revisar amanhã", "2030-01-02"),
        ):
            with self.subTest(text=text):
                data = self.prepare(text)["review"]["data"]
                self.assertEqual((data["title"], data["due_date"]), (title, due))

    def test_invalid_or_incomplete_commands_clarify_without_side_effects(self):
        for text in (
            "anote",
            "crie uma tarefa",
            "crie tarefa amanhã",
            "crie tarefa Ler amanhã cedo",
            "crie tarefa Ler para 2030-02-30",
            "crie tarefa Ler para 31/02/2030",
            "crie tarefa Ler e crie outra tarefa X",
            "crie tarefa Ler\ncrie tarefa B",
            "lembre-me de beber água em alguns minutos",
            "exclua nota ../fora",
            "x" * 10001,
        ):
            with self.subTest(text=text[:50]):
                self.assertEqual(self.prepare(text)["routing"], "clarification")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_missing_or_invalid_zone_never_guesses_relative_date(self):
        for zone in (None, "Not/AZone", "../outside", ""):
            self.assertEqual(
                self.prepare("crie tarefa Ler amanhã", zone)["routing"], "clarification"
            )
        self.assertEqual(
            self.prepare("crie tarefa Ler para 2030-02-01", None)["routing"], "proposal"
        )

    def test_reminder_and_civil_tomorrow_share_agenda_executor(self):
        spoken = self.prepare("lembre-me de beber água em vinte minutos")
        self.assertEqual(spoken["routing"], "proposal")
        self.assertEqual(spoken["review"]["data"]["item"]["due"], self.now[0] + 1200)
        self.commands.discard_all()
        outcome = self.prepare("lembre-me de beber água em 20 minutos")
        self.assertFalse(self.agenda.path.exists())
        self.assertEqual(outcome["review"]["data"]["item"]["due"], self.now[0] + 1200)
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        next_review = self.prepare("crie um compromisso reunião amanhã às 14:00")
        self.assertEqual(next_review["review"]["data"]["due_iso"], "2030-01-02T14:00:00-03:00")

    def test_agenda_cancel_postpone_reuse_revision_and_discard_only_owned_draft(self):
        original = self.prepare("criar um compromisso água em 20 minutos")
        self.apply(original)
        other = self.agenda.parse("criar compromisso outra em 30 minutos", "UTC")
        outcome = self.prepare("cancelar o compromisso água")
        self.commands.discard({"request_id": outcome["review"]["request_id"]})
        self.assertIn(other["draft_id"], self.agenda._drafts)
        self.assertEqual(self.apply(outcome).state, EffectState.FAILED)
        cancel = self.prepare("cancele compromisso água")
        self.apply(cancel)
        self.assertEqual(self.agenda.snapshot()["items"][0]["status"], "cancelled")

    def test_queries_search_and_open_note_do_not_prepare_effects(self):
        self.apply(self.prepare("anote uma ideia Rust"))
        self.apply(self.prepare("crie tarefa Estudar"))
        before = self.tasks.list(), self.notes.list()
        for text in (
            "minhas tarefas",
            "minhas notas",
            "buscar notas sobre Rust",
            "buscar tarefas Estudar",
            "minha agenda",
            "abrir nota " + self.notes.list()[0]["id"][:8],
        ):
            self.assertEqual(self.prepare(text)["routing"], "query")
        self.assertEqual(before, (self.tasks.list(), self.notes.list()))

    def test_ambiguous_task_names_require_unique_id_and_changed_target_rejects(self):
        self.apply(self.prepare("crie tarefa Estudar"))
        self.apply(self.prepare("crie tarefa Estudar"))
        self.assertEqual(self.prepare("conclua tarefa Estudar")["routing"], "clarification")
        task = self.tasks.list()[0]
        pending = self.prepare("conclua tarefa " + task["id"][:8])
        path = self.root / "tasks" / (task["id"] + ".json")
        value = json.loads(path.read_text())
        value["title"] = "Mudou"
        path.write_text(json.dumps(value))
        self.assertEqual(self.apply(pending).state, EffectState.FAILED)
        self.assertEqual(self.tasks.list()[0]["status"], "open")

    def test_complete_and_delete_task_and_note_use_exact_targets(self):
        self.apply(self.prepare("crie tarefa Estudar"))
        self.assertEqual(
            self.apply(self.prepare("conclua tarefa Estudar")).state, EffectState.CONFIRMED
        )
        self.assertEqual(self.tasks.list()[0]["status"], "completed")
        self.assertEqual(
            self.apply(self.prepare("exclua tarefa Estudar")).state, EffectState.CONFIRMED
        )
        self.apply(self.prepare("anote conteúdo privado"))
        identifier = self.notes.list()[0]["id"]
        pending = self.prepare("exclua nota " + identifier)
        (self.root / "notes" / (identifier + ".txt")).write_text("changed", encoding="utf-8")
        self.assertEqual(self.apply(pending).state, EffectState.FAILED)
        self.assertEqual(
            self.apply(self.prepare("exclua nota " + identifier)).state, EffectState.CONFIRMED
        )

    def test_expiry_hash_discard_and_capability_degradation_prevent_execution(self):
        outcome = self.prepare("anote conteúdo")
        changed = {**outcome, "review": {**outcome["review"], "payload_hash": "changed"}}
        self.assertEqual(self.apply(changed).state, EffectState.FAILED)
        with patch("jarvis_core.conversation_commands.time.monotonic", return_value=10**20):
            self.assertEqual(self.apply(outcome).state, EffectState.FAILED)
        outcome = self.prepare("anote conteúdo")
        self.commands.discard_all()
        self.assertEqual(self.apply(outcome).state, EffectState.FAILED)
        outcome = self.prepare("anote conteúdo")
        self.registry.publish(CapabilityStatus("notes", CapabilityState.DEGRADED))
        self.assertEqual(self.apply(outcome).state, EffectState.FAILED)
        self.assertEqual(self.notes.list(), ())

    def test_negation_and_yes_do_not_authorize_or_create_drafts(self):
        for text in (
            "sim",
            "confirmo",
            "pode executar",
            "não crie uma tarefa Estudar",
            "não " * 1500 + "crie uma tarefa teste",
        ):
            self.assertEqual(self.prepare(text)["routing"], "query")
        self.assertEqual(self.commands._pending, {})

    def test_delegate_exception_remains_uncertain_and_is_not_retried(self):
        outcome = self.prepare("anote conteúdo")
        runtime = CoreRuntime(self.registry)
        runtime.register_executor("commands", self.commands)
        request = runtime.request_approval(
            runtime.receive("Revisão").id,
            proposal(
                "commands",
                "apply",
                {key: outcome["review"][key] for key in ("request_id", "payload_hash")},
            ),
        )
        broken = Mock(side_effect=OSError("after possible effect"))
        with patch.object(self.commands, "notes", broken):
            self.assertEqual(runtime.confirm_and_execute(request).state, EffectState.UNCERTAIN)
            self.assertEqual(broken.call_count, 1)
        with self.assertRaises(ValueError):
            runtime.confirm_and_execute(request)

    def test_project_isolation_bounded_previews_and_long_list_output(self):
        outcome = self.prepare("anote conteúdo")
        other = ConversationCommands(
            self.root / "other", self.registry, self.notes, self.tasks, self.agenda
        )
        review = outcome["review"]
        self.assertEqual(
            other(
                proposal(
                    "commands",
                    "apply",
                    {key: review[key] for key in ("request_id", "payload_hash")},
                )
            ).state,
            EffectState.FAILED,
        )
        for index in range(9):
            self.prepare("anote " + str(index))
        self.assertEqual(self.prepare("anote limite")["routing"], "clarification")
        self.commands.discard_all()
        for index in range(12):
            self.apply(self.prepare('crie tarefa "' + str(index) + "X" * 490 + '"'))
        message = self.prepare("minhas tarefas")["message"]
        self.assertIn("10 de 12", message)
        self.assertLess(len(message), 10_000)

    def test_runtime_cancellation_feedback_and_restart_invalidate_consent(self):
        store = SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        runtime = CoreRuntime(self.registry, store=store)
        runtime.register_executor("commands", self.commands)
        result = runtime.process_local_reply("anote segredo", "Proposta revisada")
        outcome = self.prepare("anote segredo")
        request = runtime.request_approval(
            runtime.receive("Comando revisado").id,
            proposal(
                "commands",
                "apply",
                {key: outcome["review"][key] for key in ("request_id", "payload_hash")},
            ),
        )
        receipt = runtime.cancel_request(request)
        runtime.command_feedback(result.turn.id, receipt)
        self.assertEqual(store.approval_audit(request.approval_id).state, "invalidated")
        self.assertEqual(len(runtime.recent_messages()), 3)
        with self.assertRaises(ValueError):
            runtime.confirm_and_execute(request)
        restarted = CoreRuntime(
            self.registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        self.assertEqual(len(restarted.recent_messages()), 3)
        self.assertEqual(self.notes.list(), ())
