from unittest.mock import patch

from jarvis_core.agenda import LocalAgenda, wall_stamp
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.conversation_commands import ConversationCommands, fingerprint
from jarvis_core.media import MediaControl
from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.productivity import ProductivityHub
from jarvis_core.receipts import EffectState
from jarvis_core.tasks import LocalTaskExecutor
from regression_helpers import OfflineCase, proposal
from test_media import FakeEndpoint

ZONE = "America/Sao_Paulo"


class UndoCase(OfflineCase):
    def setUp(self):
        super().setUp()
        self.registry = CapabilityRegistry()
        for name in ("notes", "tasks", "agenda", "commands", "media"):
            self.registry.publish(CapabilityStatus(name, CapabilityState.READY))
        self.now = [wall_stamp("2030-01-02T01:00", "UTC")]
        self.notes = LocalNoteExecutor(self.root / "notes")
        self.tasks = LocalTaskExecutor(self.root / "tasks")
        self.agenda = LocalAgenda(
            self.root, ProductivityHub(self.root, self.tasks), clock=lambda: self.now[0]
        )
        self.endpoint = FakeEndpoint()
        self.media = MediaControl(self.registry, worker=self.endpoint, platform="win32")
        self.commands = ConversationCommands(
            self.root,
            self.registry,
            self.notes,
            self.tasks,
            self.agenda,
            clock=lambda: self.now[0],
            media=self.media,
        )

    def apply(self, outcome):
        review = outcome["review"]
        return self.commands(
            proposal(
                "commands",
                "apply",
                {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
            )
        )

    def run_command(self, text):
        outcome = self.commands.prepare(text, ZONE)
        self.assertEqual(outcome["routing"], "proposal", (text, outcome))
        receipt = self.apply(outcome)
        self.assertEqual(receipt.state, EffectState.CONFIRMED, (text, receipt.message))
        return receipt

    def undo(self):
        return self.commands.prepare("desfazer a última ação", ZONE)


class RecognitionTests(UndoCase):
    def test_phrases_are_exact_and_negation_never_prepares_anything(self):
        for text in (
            "desfazer",
            "Desfaz isso",
            "Jarvis, desfaça a última ação.",
            "desfazer a ultima acao",
            "desfazer o último comando!",
        ):
            self.assertTrue(self.commands.recognizes(text), text)
        for text in (
            "como desfazer um commit no git?",
            "desfazer tudo",
            "desfazer a nota de ontem",
            "quero desfazer isso e aquilo",
            "refazer",
        ):
            self.assertFalse(self.commands.recognizes(text), text)
        outcome = self.commands.prepare("não desfaça", ZONE)
        self.assertEqual(outcome["routing"], "query")
        self.assertEqual(self.commands._pending, {})

    def test_nothing_to_undo_is_a_local_answer(self):
        outcome = self.undo()
        self.assertEqual(outcome["routing"], "query")
        self.assertIn("Não há ação recente", outcome["message"])
        self.assertEqual(self.commands._pending, {})


class ReversibleActionTests(UndoCase):
    def test_note_creation_is_undone_only_after_a_reviewed_confirmation(self):
        receipt = self.run_command("anote comprar café")
        note_id = receipt.evidence["note_id"]
        self.assertEqual(len(self.notes.list()), 1)
        outcome = self.undo()
        self.assertEqual(outcome["routing"], "proposal")
        self.assertEqual((outcome["review"]["capability"], outcome["review"]["action"]), ("notes", "delete"))
        self.assertIn("Desfazer", outcome["review"]["data"]["undo"])
        self.assertEqual(outcome["review"]["data"]["id"], note_id)
        self.assertEqual(len(self.notes.list()), 1)  # a review changes nothing
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertEqual(self.notes.list(), ())
        self.assertIn("Não há ação recente", self.undo()["message"])

    def test_task_creation_is_undone_unless_the_task_changed(self):
        receipt = self.run_command("crie uma tarefa para estudar Rust")
        task_id = receipt.evidence["task_id"]
        outcome = self.undo()
        self.assertEqual((outcome["review"]["capability"], outcome["review"]["action"]), ("tasks", "delete"))
        self.assertEqual(outcome["review"]["data"]["id"], task_id)
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertEqual(self.tasks.list(), ())

        receipt = self.run_command("crie uma tarefa para revisar o relatório")
        task_id = receipt.evidence["task_id"]
        completed = self.tasks(proposal("tasks", "complete", {"task_id": task_id}))
        self.assertEqual(completed.state, EffectState.CONFIRMED)
        outcome = self.undo()
        self.assertEqual(outcome["routing"], "clarification")
        self.assertIn("mudou", outcome["message"])
        self.assertEqual(len(self.tasks.list()), 1)

    def test_completing_a_task_by_command_is_undone_by_reopening_it(self):
        task_id = self.run_command("crie uma tarefa para estudar Rust").evidence["task_id"]
        self.run_command("conclua tarefa " + task_id)
        self.assertEqual(self.tasks.list()[0]["status"], "completed")
        outcome = self.undo()
        self.assertEqual((outcome["review"]["capability"], outcome["review"]["action"]), ("tasks", "reopen"))
        self.assertEqual(outcome["review"]["data"]["id"], task_id)
        self.assertEqual(self.tasks.list()[0]["status"], "completed", "a review changes nothing")
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        reopened = self.tasks.list()[0]
        self.assertEqual((reopened["status"], reopened["title"]), ("open", "estudar Rust"))
        # The undo itself was consumed and is not undoable; the older creation is the next entry.
        older = self.undo()
        self.assertEqual(
            (older["review"]["capability"], older["review"]["action"]), ("tasks", "delete")
        )
        self.assertIn("acabou de criar", older["review"]["data"]["undo"])

    def test_a_completed_task_that_changed_or_was_removed_is_not_reopened(self):
        task_id = self.run_command("crie uma tarefa para estudar Rust").evidence["task_id"]
        self.run_command("conclua tarefa " + task_id)
        self.tasks(proposal("tasks", "update", {"task_id": task_id, "title": "outro título", "due_date": None}))
        outcome = self.undo()
        self.assertEqual(outcome["routing"], "clarification")
        self.assertIn("mudou", outcome["message"])
        self.assertEqual(self.tasks.list()[0]["status"], "completed")

    def test_the_target_changing_after_the_review_does_not_reopen_it(self):
        task_id = self.run_command("crie uma tarefa para estudar Rust").evidence["task_id"]
        self.run_command("conclua tarefa " + task_id)
        outcome = self.undo()
        self.tasks(proposal("tasks", "update", {"task_id": task_id, "title": "mudou depois", "due_date": None}))
        receipt = self.apply(outcome)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIs(receipt.evidence["execution_skipped"], True)
        self.assertEqual(self.tasks.list()[0]["status"], "completed")

    def test_the_reopen_action_only_works_on_a_completed_task(self):
        created = self.tasks(proposal("tasks", "create", {"title": "x", "due_date": None, "assignee": ""}))
        task_id = created.evidence["task_id"]
        self.assertEqual(self.tasks(proposal("tasks", "reopen", {"task_id": task_id})).state, EffectState.FAILED)
        self.assertEqual(self.tasks(proposal("tasks", "reopen", {"task_id": "../x"})).state, EffectState.FAILED)
        self.assertEqual(self.tasks(proposal("tasks", "reopen", {"task_id": "ffffffffffffffffffffffffffffffff"})).state, EffectState.FAILED)

    def test_target_changed_between_review_and_confirmation_does_nothing(self):
        self.run_command("anote não perder isto")
        outcome = self.undo()
        note_id = outcome["review"]["data"]["id"]
        (self.root / "notes" / f"{note_id}.txt").write_text("outro texto\n", encoding="utf-8")
        receipt = self.apply(outcome)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIs(receipt.evidence["execution_skipped"], True)
        self.assertEqual(len(self.notes.list()), 1)
        # Nothing ran, so the entry stays but now describes a changed note: refuse clearly.
        self.assertEqual(self.undo()["routing"], "clarification")

    def test_agenda_reminder_creation_is_cancelled_by_undo(self):
        receipt = self.run_command("lembre-me de beber água em 20 minutos")
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        outcome = self.undo()
        self.assertEqual(outcome["routing"], "proposal", outcome)
        self.assertEqual(outcome["review"]["capability"], "agenda")
        self.assertEqual(outcome["review"]["data"]["operation"], "cancel")
        self.assertIn("Desfazer", outcome["review"]["data"]["undo"])
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        statuses = [item["status"] for item in self.agenda.snapshot()["items"]]
        self.assertEqual(statuses, ["cancelled"])

    def test_volume_and_mute_return_to_the_state_seen_at_review(self):
        self.endpoint.volume, self.endpoint.muted = 40, False
        self.run_command("defina o volume para 75")
        self.assertEqual(self.endpoint.volume, 75)
        outcome = self.undo()
        self.assertEqual((outcome["review"]["capability"], outcome["review"]["action"]), ("media", "set_volume"))
        self.assertEqual(outcome["review"]["data"]["level"], 40)
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertEqual(self.endpoint.volume, 40)
        self.assertIn("Não há ação recente", self.undo()["message"])

        self.run_command("aumente o volume em 10")
        self.assertEqual(self.endpoint.volume, 50)
        self.assertEqual(self.undo()["review"]["data"]["level"], 40)
        self.commands.discard_all()

        self.run_command("silencie o som")
        self.assertTrue(self.endpoint.muted)
        outcome = self.undo()
        self.assertEqual((outcome["review"]["action"], outcome["review"]["data"]["muted"]), ("set_mute", False))
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertFalse(self.endpoint.muted)


class LastActionRuleTests(UndoCase):
    def test_a_newer_action_replaces_the_entry_and_irreversible_ones_clear_it(self):
        self.run_command("anote primeira")
        self.run_command("crie uma tarefa para segunda")
        outcome = self.undo()
        self.assertEqual(outcome["review"]["capability"], "tasks")
        self.commands.discard_all()
        self.run_command("anote terceira")
        key = self.apply(self.commands.prepare("próxima faixa", ZONE))
        self.assertEqual(key.state, EffectState.DISPATCHED)  # a media key cannot be undone
        self.assertIn("Não há ação recente", self.undo()["message"])
        self.assertEqual(len(self.notes.list()), 2)

    def test_unconfirmed_results_and_irreversible_commands_never_offer_undo(self):
        self.run_command("anote algo")
        failing = self.commands.prepare("conclua tarefa abcdef", ZONE)
        self.assertEqual(failing["routing"], "clarification")
        # A clarification executes nothing, so the note is still the last action.
        self.assertEqual(self.undo()["review"]["capability"], "notes")
        self.commands.discard_all()
        self.run_command("anote outra")
        # Without a readable previous state the change is still reviewable, but an
        # interrupted result (possible effect) must clear any undo entry.
        self.endpoint.failure = True
        outcome = self.commands.prepare("silencie o som", ZONE)
        self.assertEqual(outcome["routing"], "proposal")
        self.assertEqual(self.apply(outcome).state, EffectState.UNCERTAIN)
        self.assertIn("Não há ação recente", self.undo()["message"])

    def test_failed_execution_without_effect_keeps_the_earlier_entry(self):
        self.run_command("anote preservar")
        outcome = self.commands.prepare("silencie o som", ZONE)
        self.registry.publish(CapabilityStatus("media", CapabilityState.DISABLED))
        receipt = self.apply(outcome)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertEqual(self.undo()["review"]["capability"], "notes")

    def test_entry_expires_and_a_project_change_clears_it(self):
        self.run_command("anote efêmera")
        base = self.commands._undo["expires"]
        with patch("jarvis_core.conversation_commands.time.monotonic", return_value=base + 1):
            self.assertIn("Não há ação recente", self.undo()["message"])
        self.assertIsNone(self.commands._undo)
        self.run_command("anote outra")
        self.commands.discard_all()
        self.assertIn("Não há ação recente", self.undo()["message"])

    def test_undoing_is_not_undoable_and_a_stale_review_is_refused(self):
        self.run_command("anote única")
        outcome = self.undo()
        self.assertEqual(self.apply(outcome).state, EffectState.CONFIRMED)
        self.assertIsNone(self.commands._undo)
        self.assertEqual(self.apply(outcome).state, EffectState.FAILED)
        self.assertEqual(self.notes.list(), ())

    def test_undo_review_counts_against_the_pending_limit_and_discard_keeps_the_entry(self):
        self.run_command("anote guardada")
        outcome = self.undo()
        self.commands.discard({"request_id": outcome["review"]["request_id"]})
        self.assertEqual(self.undo()["routing"], "proposal")
        self.assertEqual(
            fingerprint(self.notes.read(self.commands._undo["id"])), self.commands._undo["expected"]
        )
