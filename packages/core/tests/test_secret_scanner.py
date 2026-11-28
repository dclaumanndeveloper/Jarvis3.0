"""Testes sintéticos e determinísticos do scanner de segredos e PII (Fase 17.2)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from jarvis_core import ai_worker, meeting_worker
from jarvis_core.ai_providers import AIProviders
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.conversation import DeterministicResponder, LocalAIResponder
from jarvis_core.local_api import LocalApiServer
from jarvis_core.runtime import CoreRuntime
from jarvis_core.secret_scanner import mask_secrets, scan_secrets
from jarvis_core.storage import SQLiteRuntimeStore
from regression_helpers import proposal


class _OpenerResponse:
    def __init__(self, body: dict) -> None:
        self._raw = json.dumps(body).encode("utf-8")

    def read(self, limit: int = -1) -> bytes:
        return self._raw[:limit] if limit >= 0 else self._raw

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class _Vault:
    def __init__(self, items: dict[tuple[str, str], str]) -> None:
        self._items = dict(items)

    def get_password(self, service: str, user: str) -> str | None:
        return self._items.get((service, user))


class SecretScannerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.root = Path(self._tempdir.name)
    def test_detects_and_masks_secrets_and_validates_luhn_and_cpf_without_leaking(self):
        fake_openai = "sk-proj-" + "X" * 24
        fake_github = "ghp_" + "G" * 24
        fake_pem = "-----BEGIN PRIVATE KEY-----\nMIIBVQIBADANBgkqhkiG\n-----END PRIVATE KEY-----"
        sample = (
            f"openai={fake_openai} gh={fake_github} "
            f"url=https://alice:S3nhaForte@example.com/repo "
            f"Bearer tok_super_secreto_123456 senha=\"MinhaSenha99\" "
            f"cpf_ok=111.444.777-35 cpf_bad=111.444.777-36 cpf_rep=111.111.111-11 "
            f"card_ok=4111 1111 1111 1111 card_bad=4111 1111 1111 1112 "
            f"contato=pessoa@exemplo.com "
            f"{fake_pem}"
        )

        masked, findings = mask_secrets(sample, include_pii=True)
        serialized = json.dumps(findings)
        for leaked in (
            fake_openai,
            fake_github,
            "S3nhaForte",
            "tok_super_secreto_123456",
            "MinhaSenha99",
            "111.444.777-35",
            "4111 1111 1111 1111",
            "pessoa@exemplo.com",
            "MIIBVQIBADANBgkqhkiG",
        ):
            self.assertNotIn(leaked, masked)
            self.assertNotIn(leaked, serialized)

        kinds = [item["kind"] for item in findings]
        self.assertIn("openai_key", kinds)
        self.assertIn("github_token", kinds)
        self.assertIn("url_credentials", kinds)
        self.assertIn("bearer_token", kinds)
        self.assertIn("password_assignment", kinds)
        self.assertIn("cpf", kinds)
        self.assertIn("credit_card", kinds)
        self.assertIn("email", kinds)
        self.assertIn("pem_private_key", kinds)

        # Invalid CPF/Luhn digits must remain untouched when not classified as PII.
        self.assertIn("111.444.777-36", masked)
        self.assertIn("111.111.111-11", masked)
        self.assertIn("4111 1111 1111 1112", masked)

        # When include_pii=False (e.g. local outputs), only secrets are masked.
        no_pii = scan_secrets(
            "cpf=111.444.777-35 email=a@b.co gh=" + fake_github,
            include_pii=False,
        )
        self.assertEqual([item["kind"] for item in no_pii], ["github_token"])

    def test_masks_model_inputs_and_outputs_and_preserves_json_mode(self):
        fake_key = "sk-" + "K" * 28
        captured: dict[str, object] = {}

        class _Opener:
            def open(self, request, timeout=15):
                payload = json.loads(request.data.decode("utf-8"))
                captured["prompt"] = payload["messages"][-1]["content"]
                return _OpenerResponse(
                    {
                        "choices": [
                            {
                                "finish_reason": "stop",
                                "message": {
                                    "role": "assistant",
                                    "content": "Retorno com token xoxb-123456789012-secreto",
                                },
                            }
                        ]
                    }
                )

        profile = {
            "id": "a" * 32,
            "name": "Nuvem",
            "provider": "openai",
            "model": "gpt-test",
            "url": "https://api.openai.com/v1/chat/completions",
        }
        result = ai_worker.infer(
            profile,
            "Envie meu cpf 111.444.777-35 e token ghp_" + "T" * 24,
            fake_key,
            opener=_Opener(),
        )
        self.assertNotIn("111.444.777-35", str(captured["prompt"]))
        self.assertNotIn("ghp_", str(captured["prompt"]))
        self.assertNotIn("xoxb-", result)

        meeting_sent: list[str] = []

        def fake_cloud_complete(_profile, _system, user_text, _key, **_kwargs):
            meeting_sent.append(user_text)
            return json.dumps({"summary": "ok", "api_key": "sk-proj-" + "M" * 24})

        meeting_profile = {
            "id": "b" * 32,
            "name": "Nuvem",
            "provider": "openai",
            "model": "gpt-test",
            "url": "https://api.openai.com/v1/chat/completions",
        }
        meeting_service = ai_worker.service(str(self.root), meeting_profile)
        meeting_res = meeting_worker.execute_request(
            {
                "config": meeting_profile,
                "workspace": str(self.root),
                "system": "sys",
                "user": "Contato joao@empresa.com com senha=SegredoTop",
                "max_tokens": 100,
                "json_mode": True,
            },
            vault=_Vault({(meeting_service, "api-key"): fake_key}),
            cloud_http=fake_cloud_complete,
        )
        self.assertTrue(meeting_res["sent"])
        self.assertNotIn("joao@empresa.com", meeting_sent[0])
        self.assertNotIn("SegredoTop", meeting_sent[0])
        parsed_meeting = json.loads(meeting_res["result"])
        self.assertEqual(parsed_meeting["summary"], "ok")
        self.assertNotIn("sk-proj-", parsed_meeting["api_key"])

        class _LeakyLocalClient:
            def generate(self, _text):
                return "Achado ghp_" + "L" * 24 + " em log"

        registry = CapabilityRegistry(["local_ai"])
        local_reply, kind = LocalAIResponder(
            DeterministicResponder(registry), _LeakyLocalClient()
        ).reply_with_kind("explique")
        self.assertEqual(kind, "local_ai")
        self.assertNotIn("ghp_", local_reply)

    def test_ai_providers_prepare_and_local_api_scan_endpoint(self):
        registry = CapabilityRegistry(["ai_providers", "cloud_ai"])
        registry.publish(CapabilityStatus("ai_providers", CapabilityState.READY, "Ok"))
        runtime = CoreRuntime(
            registry, store=SQLiteRuntimeStore(self.root / "runtime.sqlite3")
        )
        ai = AIProviders(self.root, registry, runtime, worker=lambda req, cancel=None: {"ok": True})
        self.addCleanup(ai.close)
        runtime.register_executor("ai_providers", ai)
        with patch("jarvis_core.ai_worker.operate", return_value={"saved": True}):
            save_review = ai.prepare(
                "save",
                {
                    "name": "OpenAI Teste",
                    "provider": "openai",
                    "model": "gpt-test",
                    "url": "https://api.openai.com/v1/chat/completions",
                    "key": "sk-proj-" + "Z" * 24,
                },
            )
            receipt = ai(
                proposal(
                    "ai_providers",
                    "apply",
                    {k: save_review[k] for k in ("request_id", "payload_hash")},
                )
            )
            if receipt.state == "dispatched" and ai._thread is not None:
                ai._thread.join(2)
                ai.drain_audit(runtime.record_scheduled_effect)
        profile_id = ai.snapshot()["profiles"][0]["id"]
        chat_review = ai.prepare(
            "chat",
            {
                "profile_id": profile_id,
                "text": "Teste cpf 111.444.777-35 e email a@b.co",
            },
        )
        self.assertTrue(chat_review["preview"]["secret_scan"]["has_findings"])
        self.assertNotIn("111.444.777-35", chat_review["preview"]["text"])
        self.assertNotIn("a@b.co", chat_review["preview"]["text"])

        server = LocalApiServer(runtime, registry)
        server.start()
        self.addCleanup(server.stop)
        req = Request(
            server.url + "/v1/security/scan-secrets",
            data=json.dumps({"text": "senha=Segredo123"}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + server.token,
            },
        )
        with urlopen(req, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            body = json.load(resp)
        self.assertTrue(body["has_findings"])
        self.assertNotIn("Segredo123", body["masked_text"])
        self.assertNotIn("Segredo123", json.dumps(body["findings"]))


if __name__ == "__main__":
    unittest.main()
