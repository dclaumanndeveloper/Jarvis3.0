from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.fact_extraction import FactExtractionError, FactExtractor
from jarvis_core.local_api import LocalApiServer
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from regression_helpers import proposal


def _api(url: str, token: str, method: str, path: str, body=None) -> tuple[int, dict]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = Request(f"{url}{path}", data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


class FactExtractionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.workspace = Path(self.tmp.name).resolve() / "ws"
        self.workspace.mkdir()
        self.extractor = FactExtractor(self.workspace)

    def test_extracts_user_only_verifies_quotes_skips_secrets_and_remembers_rejects(self) -> None:
        messages = [
            {"role": "assistant", "content": "Eu prefiro TypeScript para backend."},
            {
                "role": "user",
                "content": "Trabalho na Oficina Solar. Minha chave sk-proj-" + ("A" * 24),
            },
            {
                "role": "user",
                "content": "Lembre que prefiro cafe sem acucar.",
            },
            {
                "role": "user",
                "content": "Fato: token ghp_1234567890abcdef1234567890abcdef123456.",
            },
        ]
        cands = self.extractor.extract_candidates(messages)
        facts = [c["fact"] for c in cands]
        self.assertTrue(any("Oficina Solar" in f for f in facts))
        self.assertTrue(any("prefiro cafe sem acucar" in f for f in facts))
        self.assertFalse(any("TypeScript" in f for f in facts))
        self.assertFalse(any("ghp_" in f or "sk-proj-" in f for f in facts))
        self.assertTrue(all(c["verified_quote"] for c in cands))

        # Reject one candidate permanently; it must never be proposed again.
        coffee = next(c for c in cands if "cafe sem acucar" in c["fact"])
        rev_rej = self.extractor.prepare("reject", {"fact_hash": coffee["fact_hash"]})
        rec_rej = self.extractor(
            proposal(
                "fact_extraction",
                "reject",
                {k: rev_rej[k] for k in ("request_id", "payload_hash")},
            )
        )
        self.assertEqual(rec_rej.state.value, "confirmed")
        after_reject = [c["fact"] for c in self.extractor.extract_candidates(messages)]
        self.assertFalse(any("cafe sem acucar" in f for f in after_reject))
        with self.assertRaises(FactExtractionError):
            self.extractor.prepare(
                "accept",
                {"fact": coffee["fact"], "quote": coffee["quote"]},
            )

        # Secrets and mismatched literal quotes are refused during accept prepare.
        with self.assertRaises(FactExtractionError):
            self.extractor.prepare(
                "accept",
                {
                    "fact": "Minha chave ghp_1234567890abcdef1234567890abcdef123456",
                    "quote": "ghp_1234567890abcdef1234567890abcdef123456",
                },
            )
        with self.assertRaises(FactExtractionError):
            self.extractor.prepare(
                "accept",
                {
                    "fact": "Trabalho na Oficina Solar",
                    "quote": "Frase inventada",
                    "source_message": "Trabalho na Oficina Solar.",
                },
            )

    def test_accept_remove_backup_and_http_routes(self) -> None:
        registry = CapabilityRegistry(["fact_extraction"])
        registry.publish(CapabilityStatus("fact_extraction", CapabilityState.READY, "Ok"))
        runtime = CoreRuntime(registry, store=SQLiteRuntimeStore(self.workspace / "rt.sqlite3"))
        runtime.register_executor("fact_extraction", self.extractor)
        runtime.process_turn("Trabalho na Energia Limpa desde 2024.")

        server = LocalApiServer(runtime, registry, fact_extractor=self.extractor)
        server.start()
        self.addCleanup(server.stop)

        code, cands = _api(server.url, server.token, "POST", "/v1/facts/candidates", {"limit": 50})
        self.assertEqual(code, 200)
        self.assertEqual(len(cands["candidates"]), 1)
        cand = cands["candidates"][0]

        code, prev = _api(
            server.url,
            server.token,
            "POST",
            "/v1/fact_extraction/preview",
            {
                "action": "accept",
                "fact": cand["fact"],
                "quote": cand["quote"],
                "category": cand["category"],
            },
        )
        self.assertEqual(code, 200)
        code, prop = _api(
            server.url,
            server.token,
            "POST",
            "/v1/fact_extraction/proposals",
            {"request_id": prev["request_id"], "payload_hash": prev["payload_hash"]},
        )
        self.assertEqual(code, 201)
        code, conf = _api(
            server.url,
            server.token,
            "POST",
            f"/v1/note-proposals/{prop['approval_id']}/confirm",
            {"token": prop["token"]},
        )
        self.assertEqual(code, 200)
        self.assertEqual(conf["state"], "confirmed")

        code, facts_res = _api(server.url, server.token, "GET", "/v1/facts")
        self.assertEqual(code, 200)
        self.assertEqual(facts_res["accepted_count"], 1)
        fid = facts_res["facts"][0]["fact_id"]

        backups = LocalBackupService(self.workspace)
        zpath = backups.create(self.workspace / "backups" / "facts.zip")
        self.assertIn("fact-extraction.json", backups.preview(zpath)["files"])

        rev_rm = self.extractor.prepare("remove", {"fact_id": fid})
        rec_rm = self.extractor(
            proposal(
                "fact_extraction",
                "remove",
                {k: rev_rm[k] for k in ("request_id", "payload_hash")},
            )
        )
        self.assertEqual(rec_rm.state.value, "confirmed")
        self.assertEqual(self.extractor.status()["accepted_count"], 0)


if __name__ == "__main__":
    unittest.main()
