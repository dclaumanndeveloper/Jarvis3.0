"""Phase 15.9: a knowledge graph from your notes, where every fact is reviewed before it is kept."""

import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.knowledge_graph import KnowledgeGraph, extract_note
from jarvis_core.local_api import LocalApiServer
from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.receipts import EffectState
from jarvis_core.runtime import CoreRuntime
from regression_helpers import OfflineCase, proposal

TEXT = (
    "Ontem a Ana Souza trabalha na Acme Brasil. Carlos é irmão da Ana Souza. Eu moro em Curitiba.\n"
    "Trabalho na Globex. Minha irmã é a Beatriz. O trabalho na Acme terminou. "
    "Pedro faz parte do Clube de Xadrez; Hoje Joana estuda na USP. Ana e Pedro gostam de café."
)


def triples(items):
    return [(item["subject"], item["relation"], item["object"]) for item in items]


class ExtractTests(OfflineCase):
    def test_fixed_patterns_give_facts_with_their_literal_sentence(self):
        found = extract_note("a" * 32, TEXT)
        self.assertEqual(
            triples(found),
            [
                ("Ana Souza", "trabalha em", "Acme Brasil"),
                ("Carlos", "irmão de", "Ana Souza"),
                ("Você", "mora em", "Curitiba"),
                ("Você", "trabalha em", "Globex"),
                ("Beatriz", "irmã de", "Você"),
                ("Pedro", "faz parte de", "Clube de Xadrez"),
                ("Joana", "estuda em", "USP"),
            ],
        )
        self.assertEqual(found[0]["quote"], "Ontem a Ana Souza trabalha na Acme Brasil")
        self.assertEqual(len({item["note_digest"] for item in found}), 1)
        self.assertEqual(
            extract_note("a" * 32, "o trabalho na Acme acabou. ana trabalha na acme."), []
        )


class GraphTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.notes = LocalNoteExecutor(self.root / "notes")
        self.notes(proposal("notes", "create", {"content": TEXT}))
        self.graph = KnowledgeGraph(self.root, self.notes)

    def test_reading_suggests_and_stores_nothing(self):
        result = self.graph.candidates()
        self.assertEqual(len(result["candidates"]), 7)
        self.assertFalse((self.root / "knowledge-graph.json").exists())
        self.assertEqual(self.graph.view()["facts"], [])

    def test_confirming_rechecks_the_note_and_keeps_one_fact(self):
        candidate = self.graph.candidates()["candidates"][1]
        receipt = self.graph(proposal("knowledge", "add", candidate))
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        view = self.graph.view()
        self.assertEqual(triples(view["facts"]), [("Carlos", "irmão de", "Ana Souza")])
        self.assertEqual(view["facts"][0]["quote"], "Carlos é irmão da Ana Souza")
        self.assertEqual([entry["name"] for entry in view["entities"]], ["Ana Souza", "Carlos"])
        self.assertEqual(
            len(self.graph.candidates()["candidates"]), 6, "confirmed facts leave the list"
        )
        again = self.graph(proposal("knowledge", "add", candidate))
        self.assertEqual(again.state, EffectState.FAILED)
        self.assertIn("já está", again.message)

    def test_a_fact_the_note_does_not_give_is_refused(self):
        candidate = self.graph.candidates()["candidates"][0]
        for change in (
            {"object": "Globex"},
            {"relation": "chefe de"},
            {"relation": "odeia"},
            {"quote": "Ana Souza trabalha na Acme Brasil"},
            {"note_id": "b" * 32},
        ):
            with self.subTest(change=change):
                receipt = self.graph(proposal("knowledge", "add", {**candidate, **change}))
                self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertFalse((self.root / "knowledge-graph.json").exists())

    def test_an_edited_note_invalidates_its_suggestions(self):
        candidate = self.graph.candidates()["candidates"][0]
        path = self.root / "notes" / f"{candidate['note_id']}.txt"
        path.write_text(TEXT + " Mais uma linha.\n", encoding="utf-8")
        receipt = self.graph(proposal("knowledge", "add", candidate))
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIn("mudou", receipt.message)

    def test_removing_needs_no_confirmation_and_a_corrupt_file_is_preserved(self):
        candidate = self.graph.candidates()["candidates"][0]
        self.graph(proposal("knowledge", "add", candidate))
        identifier = self.graph.view()["facts"][0]["id"]
        self.graph.remove(identifier)
        self.assertEqual(self.graph.view()["facts"], [])
        with self.assertRaises(ValueError):
            self.graph.remove(identifier)
        stored = self.root / "knowledge-graph.json"
        stored.write_text('{"version": 1, "facts": [{"id": "x"}]}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "preservado"):
            self.graph.view()
        self.assertEqual(
            stored.read_text(encoding="utf-8"), '{"version": 1, "facts": [{"id": "x"}]}'
        )
        forged = {
            "id": "0" * 16,
            "subject": "A",
            "relation": "irmão de",
            "object": "B",
            "note_id": "a" * 32,
            "quote": "x",
            "added_at": "2030-01-01T00:00:00+00:00",
        }
        stored.write_text(json.dumps({"version": 1, "facts": [forged]}), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.graph.view()

    def test_the_graph_goes_with_the_backup(self):
        self.graph(proposal("knowledge", "add", self.graph.candidates()["candidates"][0]))
        backup = LocalBackupService(self.root).create(self.root / "backups" / "b.zip")
        self.assertIn(
            "knowledge-graph.json", LocalBackupService(self.root).preview(backup)["files"]
        )


class ApiTests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        capabilities = CapabilityRegistry(["notes", "knowledge"])
        for name in ("notes", "knowledge"):
            capabilities.publish(CapabilityStatus(name, CapabilityState.READY, "Teste."))
        self.notes = LocalNoteExecutor(self.root / "notes")
        self.notes(proposal("notes", "create", {"content": TEXT}))
        self.graph = KnowledgeGraph(self.root, self.notes)
        runtime = CoreRuntime(capabilities)
        runtime.register_executor("notes", self.notes)
        runtime.register_executor("knowledge", self.graph)
        self.server = LocalApiServer(runtime, capabilities, notes=self.notes, knowledge=self.graph)
        self.server.start()
        self.addCleanup(self.server.stop)

    def call(self, path, payload=None):
        body = None if payload is None else json.dumps(payload).encode()
        headers = {"Authorization": f"Bearer {self.server.token}"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = Request(
            self.server.url + path,
            data=body,
            method="GET" if body is None else "POST",
            headers=headers,
        )
        try:
            with urlopen(request, timeout=2) as response:
                return response.status, json.loads(response.read())
        except HTTPError as error:
            with error:
                return error.code, json.loads(error.read())

    def test_each_fact_is_a_reviewed_proposal_confirmed_on_its_own(self):
        status, result = self.call("/v1/knowledge/candidates")
        self.assertEqual(status, 200)
        first, second = result["candidates"][:2]
        status, review = self.call("/v1/knowledge-proposals", first)
        self.assertEqual(status, 201, review)
        self.assertIn("Ana Souza — trabalha em — Acme Brasil", review["proposal"]["summary"])
        self.assertEqual(self.call("/v1/knowledge")[1]["facts"], [], "proposing stores nothing")
        status, receipt = self.call(
            f"/v1/note-proposals/{review['approval_id']}/confirm", {"token": review["token"]}
        )
        self.assertEqual((status, receipt["state"]), (200, "confirmed"), receipt)
        self.assertEqual(len(self.call("/v1/knowledge")[1]["facts"]), 1)
        status, refused = self.call("/v1/knowledge-proposals", {**second, "object": "Marte"})
        self.assertEqual(status, 422)
        self.assertIn("não dá mais", refused["message"])
        fact = self.call("/v1/knowledge")[1]["facts"][0]["id"]
        self.assertEqual(self.call("/v1/knowledge/remove", {"fact_id": fact})[0], 200)
        self.assertEqual(self.call("/v1/knowledge")[1]["facts"], [])
