import json
from pathlib import Path

from jarvis_core import ai_worker, edit_model, research_synthesis_worker
from regression_helpers import OfflineCase
from test_developer_llama import CLOUD, Opener, completion
from test_research_cloud import FakeVault
from test_research_synthesis import QUOTE

KEY = "sk-synthetic-" + "G" * 32
TOKEN = "ghp_" + "a1B2c3D4e5" * 3


class DeveloperCloudEditGuardTests(OfflineCase):
    def test_a_secret_in_a_file_or_in_the_instruction_blocks_the_send_without_leaking_it(self):
        clean = {"path": "src/ok.ts", "content": "export const v = 1;\n"}
        dirty = {"path": "src/secret/config.ts", "content": f"const token = '{TOKEN}';\n"}
        opener = Opener()
        for instruction, files, where in (
            ("trocar valor", [clean, dirty], "arquivo 2"),
            (f"use {TOKEN} na chamada", [clean], "instrução"),
        ):
            with self.assertRaises(edit_model.CloudEditRefused) as caught:
                edit_model.cloud_edit(CLOUD, instruction, files, KEY, opener=opener)
            message = str(caught.exception)
            self.assertTrue(caught.exception.pre_send)
            self.assertIn(where, message.lower())
            self.assertIn("github_token", message)
            self.assertNotIn(TOKEN, message)
            self.assertNotIn("secret/config", message)
        self.assertEqual(opener.requests, [])

    def test_ordinary_code_with_an_email_or_a_short_password_word_is_still_sent(self):
        answer = {"files": [{"path": "a.py", "content": "x = 2\n"}]}
        opener = Opener(completion(json.dumps(answer)))
        files = [
            {"path": "a.py", "content": "# autor: dev@example.com\npassword_field = None\nx = 1\n"}
        ]
        self.assertEqual(edit_model.cloud_edit(CLOUD, "mudar x", files, KEY, opener=opener), answer)
        self.assertEqual(len(opener.requests), 1)


class ResearchCloudMaskingTests(OfflineCase):
    def test_question_criteria_and_sources_are_masked_and_validated_against_the_masked_text(self):
        workspace = str(self.root / "proj")
        Path(workspace).mkdir()
        vault = FakeVault({(ai_worker.service(workspace, CLOUD), "api-key"): KEY})
        text = f"{QUOTE} Contato: ana@example.com, chave {TOKEN}."
        request = {
            "engine": "cloud",
            "workspace": workspace,
            "config": CLOUD,
            "question": f"O que diz a fonte? (token {TOKEN})",
            "criteria": None,
            "sources": [
                {"label": "S1", "title": "Fonte 1", "url": "https://example.org/1", "text": text}
            ],
        }
        reply = {
            "findings": [{"text": "Achado.", "evidence": [{"source": "S1", "quote": QUOTE}]}],
            "disagreements": [],
            "gaps": ["Lacuna."],
        }
        opener = Opener(completion(json.dumps(reply)))
        out = research_synthesis_worker.execute_request(
            request,
            vault=vault,
            cloud_http=lambda p, s, u, k, **kw: edit_model.cloud_json(
                p, s, u, k, opener=opener, **kw
            ),
        )
        self.assertEqual(out, {"result": reply, "sent": True})
        wire = opener.requests[0][0].data.decode("utf-8")
        self.assertNotIn(TOKEN, wire)
        self.assertNotIn("ana@example.com", wire)
        self.assertIn(
            QUOTE, json.loads(json.loads(wire)["messages"][1]["content"])["sources"][0]["text"]
        )
