"""Testes sintéticos e offline da busca híbrida BM25 + embeddings com RRF (Fase 18.2)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core.ai_providers import AIProviders
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.document_index import DocumentIndex
from jarvis_core.hybrid_search import HybridSearch, bm25_search_documents, rrf_fuse
from jarvis_core.local_api import LocalApiServer
from jarvis_core.runtime import CoreRuntime
from jarvis_core.semantic_memory import SemanticMemory
from jarvis_core.turns import ActionProposal
from regression_helpers import proposal


class HybridSearchTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.root = Path(self._tempdir.name).resolve()
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.docs_dir = self.root / "docs"
        self.docs_dir.mkdir()
        (self.docs_dir / "contrato.md").write_text(
            "Contrato de garantia e prazo de entrega do fornecedor alfa.",
            encoding="utf-8",
        )
        (self.docs_dir / "financeiro.md").write_text(
            "Relatorio trimestral de caixa, receitas e despesas operacionais.",
            encoding="utf-8",
        )
        self.idx = DocumentIndex(self.workspace)
        rev = self.idx.prepare("add_folder", {"path": str(self.docs_dir)})
        rec = self.idx(
            ActionProposal(
                "documents",
                "add_folder",
                {k: rev[k] for k in ("request_id", "payload_hash")},
                "Indexar docs",
            )
        )
        self.assertEqual(rec.state, "confirmed")

    def test_rrf_fuses_bm25_and_dense_rankings_and_degrades_safely(self):
        fused = rrf_fuse(["c2", "c1"], ["c1", "c2"], bm25_weight=0.3, dense_weight=0.7)
        self.assertEqual(fused[0][0], "c1")

        # BM25-only works out of the box without any embedding model.
        bm25_hits = bm25_search_documents(self.idx, "garantia entrega")
        self.assertEqual(len(bm25_hits), 1)
        self.assertEqual(bm25_hits[0]["title"], "contrato.md")
        self.assertTrue(bm25_hits[0]["untrusted_content"])

        # Synthetic embedder gives dense boost cleanly when weights favor dense.
        def fake_embed(texts: list[str]) -> list[list[float]]:
            out = []
            for item in texts:
                lower = item.casefold()
                if "financeiro" in lower or "receitas" in lower or "trimestral" in lower:
                    out.append([1.0, 0.0])
                else:
                    out.append([0.0, 1.0])
            return out

        searcher = HybridSearch(self.idx, embedder=fake_embed)
        res = searcher.search(
            "garantia receitas trimestral",
            bm25_weight=0.2,
            dense_weight=0.8,
            use_dense=True,
        )
        self.assertEqual(res["mode"], "hybrid")
        self.assertTrue(res["dense_used"])
        self.assertEqual(res["results"][0]["title"], "financeiro.md")
        self.assertTrue(all(item["untrusted_content"] for item in res["results"]))

        # When semantic embeddings are disabled and no local profile is given, degrades to BM25.
        sem = SemanticMemory(self.workspace, memory=None)
        fallback = HybridSearch(self.idx, semantic=sem).search("garantia", use_dense=True)
        self.assertEqual(fallback["mode"], "bm25")
        self.assertFalse(fallback["dense_used"])
        self.assertTrue(fallback["degraded_reason"])

    def test_refuses_cloud_profile_and_serves_http_search(self):
        registry = CapabilityRegistry(["documents", "ai_providers", "cloud_ai", "semantic"])
        registry.publish(CapabilityStatus("documents", CapabilityState.READY, "Ok"))
        registry.publish(CapabilityStatus("ai_providers", CapabilityState.READY, "Ok"))
        runtime = CoreRuntime(registry)
        runtime.register_executor("documents", self.idx)
        ai = AIProviders(
            self.workspace,
            registry,
            runtime,
            worker=lambda req, cancel=None: {"ok": True},
        )
        self.addCleanup(ai.close)
        runtime.register_executor("ai_providers", ai)
        with patch("jarvis_core.ai_worker.operate", return_value={"saved": True}):
            srev = ai.prepare(
                "save",
                {
                    "name": "Nuvem Proibida",
                    "provider": "openai",
                    "model": "gpt-test",
                    "url": "https://api.openai.com/v1/chat/completions",
                    "key": "sk-proj-" + "Q" * 24,
                },
            )
            rec = ai(
                proposal(
                    "ai_providers",
                    "apply",
                    {k: srev[k] for k in ("request_id", "payload_hash")},
                )
            )
            if rec.state == "dispatched" and ai._thread is not None:
                ai._thread.join(2)
                ai.drain_audit(runtime.record_scheduled_effect)
        cloud_pid = ai.snapshot()["profiles"][0]["id"]

        sem = SemanticMemory(
            self.workspace,
            memory=None,
            profiles=lambda: [dict(p) for p in ai.snapshot()["profiles"]],
        )
        server = LocalApiServer(runtime, registry, documents=self.idx, semantic=sem)
        server.start()
        self.addCleanup(server.stop)
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + server.token}

        ok_req = Request(
            server.url + "/v1/documents/search",
            data=json.dumps({"query": "contrato garantia", "limit": 5}).encode("utf-8"),
            headers=headers,
        )
        with urlopen(ok_req, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            body = json.load(resp)
        self.assertEqual(body["mode"], "bm25")
        self.assertEqual(body["results"][0]["title"], "contrato.md")

        cloud_req = Request(
            server.url + "/v1/documents/search",
            data=json.dumps(
                {"query": "contrato", "use_dense": True, "profile_id": cloud_pid}
            ).encode("utf-8"),
            headers=headers,
        )
        with self.assertRaises(HTTPError) as ctx:
            urlopen(cloud_req, timeout=5)
        try:
            self.assertEqual(ctx.exception.code, 422)
        finally:
            ctx.exception.close()


if __name__ == "__main__":
    unittest.main()
