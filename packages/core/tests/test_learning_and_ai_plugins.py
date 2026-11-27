"""Tests for proposed preference learning, gap drafts, and AI plugin selection."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.identity import IdentityStore
from jarvis_core.learning_proposals import LearningProposals
from jarvis_core.plugins import PluginCatalog
from jarvis_core.receipts import EffectState
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from jarvis_core.turns import ActionProposal
from test_plugins import GOOD


class LearningAndAIPluginsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name) / "dados"
        (self.data / "plugins").mkdir(parents=True)
        (self.data / "plugins" / "clima.py").write_text(GOOD, encoding="utf-8")
        (self.data / "plugins" / "novo_nao_aprovado.py").write_text(GOOD, encoding="utf-8")

        self.executed: list[tuple[str, str, dict]] = []

        def fake_runner(root, name, command, source, arguments, permissions, timeout=15):
            self.executed.append((name, command, dict(arguments)))
            return {
                "outcome": {"ok": True, "result": f"{command}:{arguments.get('cidade', '')}"},
                "seconds": 0.01,
                "truncated": False,
                "timed_out": False,
            }

        self.registry = CapabilityRegistry()
        self.registry.publish(CapabilityStatus("identity", CapabilityState.READY))
        self.registry.publish(CapabilityStatus("plugins", CapabilityState.READY))
        self.registry.publish(CapabilityStatus("learning", CapabilityState.READY))
        self.runtime = CoreRuntime(
            self.registry, store=SQLiteRuntimeStore(self.data / "runtime.sqlite3")
        )
        self.identity = IdentityStore(self.data)
        self.plugins = PluginCatalog(self.data, runner=fake_runner)
        self.addCleanup(self.identity.close)
        self.addCleanup(self.plugins.close)

        # Approve ONLY "clima", leaving "novo_nao_aprovado" unapproved.
        rev_app = self.plugins.prepare("approve", {"name": "clima"})
        res_app = self.plugins(
            ActionProposal(
                "plugins",
                "approve",
                {"request_id": rev_app["request_id"], "payload_hash": rev_app["payload_hash"]},
                "Aprovar clima",
            )
        )
        self.assertIs(res_app.state, EffectState.CONFIRMED)

        self.learning = LearningProposals(
            self.data,
            runtime=self.runtime,
            identity=self.identity,
            plugins=self.plugins,
            local_ai={"enabled": True, "url": "http://127.0.0.1:11434", "model": "qwen"},
        )
        self.addCleanup(self.learning.close)

    def _confirm(self, action: str, review: dict):
        return self.learning(
            ActionProposal(
                "learning",
                action,
                {"request_id": review["request_id"], "payload_hash": review["payload_hash"]},
                review["summary"],
            )
        )

    def test_preference_proposal_delegates_to_identity_and_detects_base_sha_drift(self) -> None:
        rev = self.learning.prepare("propose_preference", {"tone": "direto", "name": "Jarvis Pro"})
        # Concurrent direct edit invalidates stale base_sha before confirmation.
        direct_rev = self.identity.prepare(
            "save", {"identity": {**self.identity.status()["identity"], "name": "Outro"}}
        )
        self.identity(
            ActionProposal(
                "identity",
                "save",
                {
                    "request_id": direct_rev["request_id"],
                    "payload_hash": direct_rev["payload_hash"],
                },
                "Salvar direto",
            )
        )
        stale = self._confirm("propose_preference", rev)
        self.assertIs(stale.state, EffectState.FAILED)
        self.assertEqual(self.identity.status()["identity"]["name"], "Outro")

        fresh = self.learning.prepare("propose_preference", {"tone": "direto", "name": "Jarvis V3"})
        ok = self._confirm("propose_preference", fresh)
        self.assertIs(ok.state, EffectState.CONFIRMED)
        self.assertEqual(self.identity.status()["identity"]["tone"], "direto")
        self.assertEqual(self.identity.status()["identity"]["name"], "Jarvis V3")

    def test_gap_plugin_draft_writes_only_to_plugin_drafts_never_plugins(self) -> None:
        rev = self.learning.prepare("propose_plugin_draft", {"gap_id": "resumo_agenda"})
        self.assertIn("resumo_agenda.py", rev["preview"]["target"])
        res = self._confirm("propose_plugin_draft", rev)
        self.assertIs(res.state, EffectState.CONFIRMED)
        draft_file = self.data / "plugin_drafts" / "resumo_agenda.py"
        self.assertTrue(draft_file.is_file())
        self.assertFalse((self.data / "plugins" / "resumo_agenda.py").exists())
        # Draft never becomes approved or suggested by suggest_plugins.
        approved_ids = [p["id"] for p in self.learning.status()["approved_plugins"]]
        self.assertEqual(approved_ids, ["clima"])
        suggested_ids = {
            s["plugin"] for s in self.learning.suggest_plugins("resumo")["suggestions"]
        }
        self.assertEqual(suggested_ids, {"clima"})

    def test_untrusted_ai_plugin_selection_blocks_unapproved_and_never_auto_executes(self) -> None:
        # AI suggesting unapproved plugin must fail without executing anything.
        bad_rev = self.learning.prepare("draft_plugin_call", {"goal": "ver clima"})
        with patch(
            "jarvis_core.learning_proposals.OllamaClient.generate",
            return_value=json.dumps(
                {
                    "plugin": "novo_nao_aprovado",
                    "command": "clima",
                    "arguments": {"cidade": "Recife"},
                    "rationale": "teste",
                }
            ),
        ):
            bad_res = self._confirm("draft_plugin_call", bad_rev)
        self.assertIs(bad_res.state, EffectState.FAILED)
        self.assertIsNone(self.learning.status()["drafted_plugin_call"])
        self.assertEqual(self.executed, [])

        # AI suggesting wrong argument type is rejected cleanly.
        bad_arg_rev = self.learning.prepare("draft_plugin_call", {"goal": "ver clima"})
        with patch(
            "jarvis_core.learning_proposals.OllamaClient.generate",
            return_value=json.dumps(
                {
                    "plugin": "clima",
                    "command": "clima",
                    "arguments": {"cidade": 123},
                    "rationale": "tipo errado",
                }
            ),
        ):
            bad_arg_res = self._confirm("draft_plugin_call", bad_arg_rev)
        self.assertIs(bad_arg_res.state, EffectState.FAILED)
        self.assertEqual(self.executed, [])

        # Valid AI output writes ONLY an in-memory draft (auto_executed=False).
        ok_rev = self.learning.prepare("draft_plugin_call", {"goal": "ver clima em Recife"})
        with patch(
            "jarvis_core.learning_proposals.OllamaClient.generate",
            return_value=json.dumps(
                {
                    "plugin": "clima",
                    "command": "clima",
                    "arguments": {"cidade": "Recife"},
                    "rationale": "Plugin aprovado de clima.",
                }
            ),
        ):
            ok_res = self._confirm("draft_plugin_call", ok_rev)
        self.assertIs(ok_res.state, EffectState.CONFIRMED)
        self.assertEqual(self.executed, [])
        drafted = self.learning.status()["drafted_plugin_call"]
        self.assertTrue(drafted["untrusted_model_output"])
        self.assertFalse(drafted["auto_executed"])

        # Separate execute_plugin_call runs approved plugin once, and blocks hash change.
        exec_rev = self.learning.prepare(
            "execute_plugin_call",
            {
                "name": drafted["plugin"],
                "command": drafted["command"],
                "arguments": drafted["arguments"],
            },
        )
        self.assertEqual(len(self.executed), 0)
        exec_res = self._confirm("execute_plugin_call", exec_rev)
        self.assertIs(exec_res.state, EffectState.DISPATCHED)
        self.assertEqual(self.executed, [("clima", "clima", {"cidade": "Recife"})])

        # Modifying file after preview blocks execution on confirm.
        tamper_rev = self.learning.prepare(
            "execute_plugin_call",
            {"name": "clima", "command": "clima", "arguments": {"cidade": "Olinda"}},
        )
        (self.data / "plugins" / "clima.py").write_text(GOOD + "\n# tampered\n", encoding="utf-8")
        tamper_res = self._confirm("execute_plugin_call", tamper_rev)
        self.assertIs(tamper_res.state, EffectState.FAILED)
        self.assertEqual(len(self.executed), 1)

    def test_cloud_plugin_suggestion_post_send_error_is_uncertain_without_retry(self) -> None:
        ws = self.data / "ws"
        ws.mkdir()
        cloud_profile = {
            "id": "a" * 32,
            "name": "OpenAI Teste",
            "provider": "openai",
            "model": "gpt-4o-mini",
            "url": "https://api.openai.com/v1/chat/completions",
        }
        lp = LearningProposals(
            self.data,
            identity=self.identity,
            plugins=self.plugins,
            profiles=lambda pid=None: [cloud_profile] if pid is None else cloud_profile,
            ai_workspace=lambda: str(ws),
            cloud_worker=lambda req: {"error": "Timeout após envio.", "applied": True},
        )
        self.addCleanup(lp.close)
        rev = lp.prepare("draft_plugin_call", {"goal": "ver clima", "profile_id": "a" * 32})
        self.assertTrue(rev["preview"]["cloud"])
        self.assertIn("FORA DO COMPUTADOR", rev["preview"]["effect"])
        self.assertIn("ver clima", rev["preview"]["sent_text"])
        receipt = lp(
            ActionProposal(
                "learning",
                "draft_plugin_call",
                {"request_id": rev["request_id"], "payload_hash": rev["payload_hash"]},
                rev["summary"],
            )
        )
        self.assertIs(receipt.state, EffectState.UNCERTAIN)
        # Replaying consumed review fails cleanly without retry.
        replay = lp(
            ActionProposal(
                "learning",
                "draft_plugin_call",
                {"request_id": rev["request_id"], "payload_hash": rev["payload_hash"]},
                rev["summary"],
            )
        )
        self.assertIs(replay.state, EffectState.FAILED)


if __name__ == "__main__":
    unittest.main()
