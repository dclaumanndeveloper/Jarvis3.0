from dataclasses import asdict
import json
from threading import Event
from unittest.mock import patch

from regression_helpers import OfflineCase, proposal
from jarvis_core.memory import LocalMemoryIndex
from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.receipts import EffectState
from jarvis_core.semantic_memory import SemanticMemory, normalized
from jarvis_core.tasks import LocalTaskExecutor


class SemanticMemoryRegressionTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.notes = LocalNoteExecutor(self.root / "notes")
        self.tasks = LocalTaskExecutor(self.root / "tasks")
        self.memory = LocalMemoryIndex(self.root / "memory.sqlite3")
        self.service = SemanticMemory(self.root, self.memory)
        self.addCleanup(self.service.close)
        adapter = patch("jarvis_core.semantic_memory.OllamaClient")
        self.client = adapter.start()
        self.addCleanup(adapter.stop)
        self.client.return_value.model_identity.return_value = {
            "name": "embed:latest",
            "digest": "a" * 64,
        }
        self.client.return_value.embed.side_effect = lambda texts: [[1.0, 0.0] for _ in texts]
        self.settings = {"enabled": True, "url": "http://127.0.0.1:11434", "model": "embed"}

    def enable(self):
        self.assertEqual(
            self.service(proposal("semantic", "save", {"settings": self.settings})).state,
            EffectState.CONFIRMED,
        )

    def add_note(self, content="Trecho privado fictício"):
        p = proposal("notes", "create", {"content": content})
        self.assertEqual(self.notes(p).state, EffectState.CONFIRMED)
        self.memory.refresh(self.notes, self.tasks, ())
        return "note:" + p.id

    def start(self, action, value):
        preview = self.service.preview(action, value)
        result = self.service(
            proposal(
                "semantic", action, {key: preview[key] for key in ("request_id", "payload_hash")}
            )
        )
        return result, preview

    def test_disabled_status_has_no_network_or_database_side_effect(self):
        self.assertFalse(self.service.status()["settings"]["enabled"])
        self.assertFalse(self.service.path.exists())
        with self.assertRaises(ValueError):
            self.service.preview("query", "abc")
        self.client.assert_not_called()

    def test_save_and_preview_do_not_generate_vectors(self):
        self.enable()
        identifier = self.add_note()
        preview = self.service.preview("build", [identifier])
        self.assertEqual(preview["entries"], [asdict(self.memory.entries([identifier])[0])])
        self.assertEqual(self.service.status()["count"], 0)
        self.client.return_value.embed.assert_not_called()

    def test_changed_hash_or_discarded_preview_cannot_execute(self):
        self.enable()
        preview = self.service.preview("build", [self.add_note()])
        self.assertEqual(
            self.service(
                proposal(
                    "semantic",
                    "build",
                    {"request_id": preview["request_id"], "payload_hash": "wrong"},
                )
            ).state,
            EffectState.FAILED,
        )
        self.service.discard()
        self.assertEqual(
            self.service(proposal("semantic", "build", preview)).state, EffectState.FAILED
        )
        self.client.return_value.embed.assert_not_called()

    def test_build_is_atomic_when_a_later_batch_has_invalid_vectors(self):
        self.enable()
        identifiers = [self.add_note(f"Nota {index}") for index in range(5)]
        self.client.return_value.embed.side_effect = [[[1.0, 0.0]] * 4, [[float("nan"), 0.0]]]
        receipt, _ = self.start("build", identifiers)
        self.assertEqual(receipt.state, EffectState.DISPATCHED)
        self.join(self.service)
        self.assertEqual(self.service.status()["state"], "failed")
        self.assertEqual(self.service.status()["count"], 0)

    def test_changed_model_digest_rejects_build(self):
        self.enable()
        identifier = self.add_note()
        self.client.return_value.model_identity.side_effect = [
            {"name": "embed:latest", "digest": "a" * 64},
            {"name": "embed:latest", "digest": "b" * 64},
        ]
        self.start("build", [identifier])
        self.join(self.service)
        self.assertEqual(self.service.status()["count"], 0)
        self.assertEqual(self.service.status()["state"], "failed")
        self.client.return_value.embed.assert_not_called()

    def test_search_ignores_excluded_entries_and_preserves_other_project(self):
        self.enable()
        identifier = self.add_note()
        self.start("build", [identifier])
        self.join(self.service)
        self.start("query", "consulta")
        self.join(self.service)
        self.assertEqual(self.service.status()["results"][0]["id"], identifier)
        self.memory.exclude(identifier)
        self.start("query", "consulta")
        self.join(self.service)
        self.assertEqual(self.service.status()["results"], [])
        other_root = self.root / "other"
        other = SemanticMemory(other_root, LocalMemoryIndex(other_root / "memory.sqlite3"))
        self.addCleanup(other.close)
        self.assertEqual(other.status()["count"], 0)
        self.assertFalse(other.settings()["enabled"])
        with self.assertRaises(ValueError):
            other.entries([identifier])

    def test_cancel_during_embedding_never_commits_the_batch(self):
        self.enable()
        identifier = self.add_note()
        entered, release = Event(), Event()
        self.addCleanup(release.set)

        def embed(texts):
            entered.set()
            if not release.wait(3):
                raise TimeoutError()
            return [[1.0, 0.0]]

        self.client.return_value.embed.side_effect = embed
        self.start("build", [identifier])
        self.assertTrue(entered.wait(3))
        self.service.discard()
        release.set()
        self.join(self.service)
        self.assertEqual(self.service.status()["count"], 0)
        self.assertEqual(self.service.status()["results"], [])

    def test_clear_preserves_originals_and_audit_does_not_contain_excerpt(self):
        self.enable()
        identifier = self.add_note()
        self.start("build", [identifier])
        self.join(self.service)
        events = []
        self.service.drain_audit(
            lambda summary, receipt: events.append(
                (summary, receipt.message, dict(receipt.evidence))
            )
        )
        self.assertNotIn("Trecho privado fictício", json.dumps(events, ensure_ascii=False))
        self.assertEqual(self.service(proposal("semantic", "clear")).state, EffectState.CONFIRMED)
        self.assertEqual(self.service.status()["count"], 0)
        self.assertTrue(self.memory.entries([identifier]))

    def test_zero_nonfinite_and_boolean_vectors_are_rejected(self):
        for vector in ([0, 0], [True, 1], [float("inf")], [], [1] * 4097):
            with self.subTest(vector_size=len(vector)), self.assertRaises(ValueError):
                normalized(vector)
