"""The read-only map of how memory items relate: word overlap, explained, bounded, stable."""

import json
from dataclasses import dataclass
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from jarvis_core import memory_graph
from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry
from jarvis_core.local_api import LocalApiServer
from jarvis_core.memory import LocalMemoryIndex
from jarvis_core.memory_graph import MAX_EDGES, MAX_NEIGHBORS, MAX_NODES, build_graph, tokens
from jarvis_core.notes import LocalNoteExecutor
from jarvis_core.runtime import CoreRuntime
from jarvis_core.tasks import LocalTaskExecutor
from jarvis_core.turns import ActionProposal
from regression_helpers import OfflineCase


@dataclass(frozen=True)
class Entry:
    id: str
    source: str
    title: str
    excerpt: str = ""


TRIP = [
    Entry(
        "n1",
        "note",
        "Viagem para Curitiba",
        "Reservar hotel em Curitiba para o orçamento da viagem",
    ),
    Entry("t1", "task", "Orçamento da viagem", "Comparar preços do hotel e passagens"),
    Entry("n2", "note", "Receita de bolo", "Farinha, ovos e açúcar"),
    Entry("c1", "conversation", "Dúvida", "Quanto custa a viagem a Curitiba?"),
]


def edges(graph):
    return {(e["a"], e["b"]): e for e in graph["edges"]}


class TokenTests(OfflineCase):
    def test_words_are_folded_filtered_and_remember_their_accented_form(self):
        forms = {}
        found = tokens("Orçamento da VIAGEM, 2025, para ABC e Ação!", forms)
        self.assertEqual(found, {"orcamento", "viagem", "acao"})
        self.assertEqual(forms["orcamento"], "orçamento")
        self.assertEqual(tokens("para como sobre também", None), set())
        self.assertEqual(tokens("x" * 40), set(), "absurdly long words are not words")
        self.assertEqual(tokens("2025 12345"), set(), "numbers alone carry no topic")
        self.assertEqual(tokens(None), set())


class GraphTests(OfflineCase):
    def test_related_items_are_linked_with_the_words_that_explain_them(self):
        graph = build_graph(TRIP)
        found = edges(graph)
        self.assertIn(("n1", "t1"), found)
        self.assertEqual(set(found[("n1", "t1")]["terms"]), {"hotel", "viagem", "orçamento"})
        self.assertIn(("n1", "c1"), found)
        self.assertEqual(set(found[("n1", "c1")]["terms"]), {"curitiba", "viagem"})
        cake = next(node for node in graph["nodes"] if node["id"] == "n2")
        self.assertEqual(cake["degree"], 0)
        self.assertEqual(graph["stats"], {"nodes": 4, "edges": 2, "linked": 3, "isolated": 1})
        self.assertEqual(sorted(graph["groups"]), [1, 3])
        groups = {node["id"]: node["group"] for node in graph["nodes"]}
        self.assertEqual(groups["n1"], groups["t1"])
        self.assertEqual(groups["n1"], groups["c1"])
        self.assertNotEqual(groups["n1"], groups["n2"])
        self.assertIn("não por significado", graph["note"])

    def test_every_edge_has_a_positive_score_two_known_nodes_and_at_most_three_terms(self):
        graph = build_graph(TRIP)
        ids = {node["id"] for node in graph["nodes"]}
        for edge in graph["edges"]:
            self.assertGreater(edge["score"], 0)
            self.assertTrue({edge["a"], edge["b"]} <= ids)
            self.assertNotEqual(edge["a"], edge["b"])
            self.assertTrue(1 <= len(edge["terms"]) <= 3)

    def test_a_single_shared_word_links_only_when_it_is_rare(self):
        pair = [
            Entry("a", "note", "Reunião Fernanda", "pauta"),
            Entry("b", "note", "Almoço Fernanda", "menu"),
        ]
        self.assertIn(
            ("a", "b"), edges(build_graph(pair)), "a name shared by exactly two items is a link"
        )
        crowd = [Entry(str(i), "note", f"Reunião Fernanda {i}x", "pauta") for i in range(6)]
        self.assertEqual(
            build_graph(crowd)["edges"], [], "a word in every item says nothing about a pair"
        )
        short = [Entry("a", "note", "Casa", ""), Entry("b", "note", "Casa", "")]
        self.assertEqual(build_graph(short)["edges"], [], "a short single word is too weak")

    def test_a_word_in_most_items_is_ignored(self):
        items = [
            Entry(str(i), "note", f"projeto atlas tema{i}", f"particular{i}") for i in range(10)
        ]
        self.assertEqual(build_graph(items)["edges"], [])

    def test_the_result_is_deterministic_and_does_not_depend_on_input_order_of_equal_scores(self):
        self.assertEqual(build_graph(TRIP), build_graph(TRIP))
        self.assertEqual(json.dumps(build_graph(TRIP)), json.dumps(build_graph(list(TRIP))))

    def test_limits_hold_on_a_large_memory(self):
        words = [f"palavra{chr(97 + i)}{chr(97 + j)}" for i in range(12) for j in range(12)]
        entries = [
            Entry(
                f"e{n}",
                "note",
                f"{words[n % 40]} {words[(n * 3) % 50]}",
                " ".join(words[n % 30 : n % 30 + 6]),
            )
            for n in range(MAX_NODES + 60)
        ]
        graph = build_graph(entries)
        self.assertEqual(len(graph["nodes"]), MAX_NODES)
        self.assertLessEqual(len(graph["edges"]), MAX_EDGES)
        self.assertTrue(all(node["degree"] <= MAX_NEIGHBORS for node in graph["nodes"]))
        self.assertEqual(sum(graph["groups"]), MAX_NODES)
        self.assertEqual(graph["stats"]["linked"] + graph["stats"]["isolated"], MAX_NODES)

    def test_the_pair_budget_bounds_the_work_and_still_answers(self):
        from unittest.mock import patch

        with patch.object(memory_graph, "PAIR_BUDGET", 3):
            graph = build_graph(TRIP)
        self.assertEqual(graph["stats"]["nodes"], 4)

    def test_empty_and_odd_entries_are_safe(self):
        self.assertEqual(
            build_graph([])["stats"], {"nodes": 0, "edges": 0, "linked": 0, "isolated": 0}
        )
        odd = [
            Entry("a", "note", "", ""),
            Entry("b", "note", "\x00\x07 ruído", "x"),
            Entry("c", "note", "T" * 400, ""),
        ]
        graph = build_graph(odd)
        self.assertEqual(graph["nodes"][0]["title"], "(sem título)")
        self.assertNotIn("\x00", graph["nodes"][1]["title"])
        self.assertLessEqual(len(graph["nodes"][2]["title"]), 120)

    def test_no_excerpt_text_leaves_in_the_payload(self):
        secret = Entry("s", "note", "Conta", "senha-super-secreta-12345 banco corrente")
        other = Entry("t", "note", "Banco", "banco corrente agência")
        payload = json.dumps(build_graph([secret, other]), ensure_ascii=False)
        self.assertNotIn("super-secreta", payload)
        self.assertNotIn("agência", payload)


class APITests(OfflineCase):
    allow_loopback = True

    def setUp(self):
        super().setUp()
        registry = CapabilityRegistry()
        self.runtime = CoreRuntime(registry)
        self.notes = LocalNoteExecutor(self.root / "notes")
        self.tasks = LocalTaskExecutor(self.root / "tasks")
        self.memory = LocalMemoryIndex(self.root / "memory.sqlite3")
        self.server = LocalApiServer(
            self.runtime,
            registry,
            notes=self.notes,
            tasks=self.tasks,
            memory=self.memory,
            backups=LocalBackupService(self.root),
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def get(self, path, token=True):
        headers = {"Authorization": "Bearer " + self.server.token} if token else {}
        try:
            with urlopen(Request(self.server.url + path, headers=headers), timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def note(self, content):
        proposal = ActionProposal("notes", "create", {"content": content}, "Salvar")
        self.notes(proposal)
        return f"note:{proposal.id}"

    def test_the_route_needs_the_token_and_maps_real_notes_without_writing_anything(self):
        self.assertEqual(self.get("/v1/memory/graph", token=False)[0], 401)
        first = self.note("Planejar viagem Curitiba: reservar hotel e comparar orçamento")
        second = self.note("Orçamento da viagem: hotel, passagens e passeios em Curitiba")
        self.note("Receita de bolo de cenoura com cobertura")
        before = sorted(path.name for path in self.root.rglob("*") if path.is_file())
        code, graph = self.get("/v1/memory/graph")
        self.assertEqual(code, 200, graph)
        ids = {node["id"] for node in graph["nodes"]}
        self.assertTrue({first, second} <= ids)
        pair = {frozenset((edge["a"], edge["b"])) for edge in graph["edges"]}
        self.assertIn(frozenset((first, second)), pair)
        self.assertEqual(graph["stats"]["nodes"], len(graph["nodes"]))
        after = sorted(path.name for path in self.root.rglob("*") if path.is_file())
        self.assertEqual(after, before, "the map is computed per request and writes no file")

    def test_an_excluded_entry_disappears_from_the_map(self):
        first = self.note("Planejar viagem Curitiba: reservar hotel")
        self.note("Orçamento da viagem: hotel e passagens para Curitiba")
        self.assertIn(first, {node["id"] for node in self.get("/v1/memory/graph")[1]["nodes"]})
        self.assertTrue(self.memory.exclude(first))
        self.assertNotIn(first, {node["id"] for node in self.get("/v1/memory/graph")[1]["nodes"]})

    def test_without_memory_the_route_is_unavailable(self):
        registry = CapabilityRegistry()
        bare = LocalApiServer(
            CoreRuntime(registry), registry, backups=LocalBackupService(self.root)
        )
        bare.start()
        self.addCleanup(bare.stop)
        request = Request(
            bare.url + "/v1/memory/graph", headers={"Authorization": "Bearer " + bare.token}
        )
        with self.assertRaises(HTTPError) as caught:
            urlopen(request, timeout=5)
        with caught.exception:
            self.assertEqual(
                (caught.exception.code, json.load(caught.exception)["error"]),
                (503, "memory_unavailable"),
            )
