from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from jarvis_core.backups import LocalBackupService
from jarvis_core.capabilities import CapabilityRegistry, CapabilityState, CapabilityStatus
from jarvis_core.identity import IdentityStore
from jarvis_core.identity import preface as identity_preface
from jarvis_core.local_api import LocalApiServer
from jarvis_core.runtime import CoreRuntime
from jarvis_core.storage import SQLiteRuntimeStore
from jarvis_core.user_profile import UserProfile, UserProfileError
from regression_helpers import proposal


def _api(url: str, token: str, method: str, path: str, body=None) -> tuple[int, dict]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = Request(f"{url}{path}", data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


class UserProfileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.workspace = Path(self.tmp.name).resolve() / "ws"
        self.workspace.mkdir()
        self.profile = UserProfile(self.workspace)

    def test_refuses_secrets_combines_with_identity_and_backs_up(self) -> None:
        self.assertFalse(self.profile.status()["saved"])

        with self.assertRaises(UserProfileError):
            self.profile.prepare(
                "save",
                {
                    "profile": {
                        "version": 1,
                        "display_name": "Daniel",
                        "role": "Engenheiro",
                        "communication_style": "direto",
                        "preferences": ["chave ghp_1234567890abcdef1234567890abcdef123456"],
                        "working_notes": "",
                    }
                },
            )

        rev = self.profile.prepare(
            "save",
            {
                "profile": {
                    "version": 1,
                    "display_name": "Daniel",
                    "role": "Engenheiro de sistemas locais",
                    "communication_style": "técnico",
                    "preferences": ["Respostas objetivas", "Sem telemetria externa"],
                    "working_notes": "Priorizar testes determinísticos offline.",
                }
            },
        )
        rec = self.profile(
            proposal(
                "user_profile",
                "save",
                {k: rev[k] for k in ("request_id", "payload_hash")},
            )
        )
        self.assertEqual(rec.state.value, "confirmed")

        ident = IdentityStore(self.workspace)
        combined = self.profile.combined_preface(identity_preface(ident.status()["identity"]))
        self.assertIn("Nome do assistente: Jarvis", combined)
        self.assertIn("Daniel", combined)
        self.assertIn("Engenheiro de sistemas locais", combined)

        backups = LocalBackupService(self.workspace)
        zpath = backups.create(self.workspace / "backups" / "profile.zip")
        self.assertIn("user-profile.json", backups.preview(zpath)["files"])

    def test_reviewed_http_lifecycle(self) -> None:
        registry = CapabilityRegistry(["user_profile", "identity"])
        registry.publish(CapabilityStatus("user_profile", CapabilityState.READY, "Ok"))
        registry.publish(CapabilityStatus("identity", CapabilityState.READY, "Ok"))
        runtime = CoreRuntime(registry, store=SQLiteRuntimeStore(self.workspace / "rt.sqlite3"))
        runtime.register_executor("user_profile", self.profile)
        ident = IdentityStore(self.workspace)

        server = LocalApiServer(
            runtime,
            registry,
            identity=ident,
            user_profile=self.profile,
        )
        server.start()
        self.addCleanup(server.stop)

        code, prev = _api(
            server.url,
            server.token,
            "POST",
            "/v1/user_profile/preview",
            {
                "action": "save",
                "profile": {
                    "version": 1,
                    "display_name": "Ana",
                    "role": "Arquiteta",
                    "communication_style": "direto",
                    "preferences": ["Português conciso"],
                    "working_notes": "",
                },
            },
        )
        self.assertEqual(code, 200)

        code, prop = _api(
            server.url,
            server.token,
            "POST",
            "/v1/user_profile/proposals",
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

        code, snap = _api(server.url, server.token, "GET", "/v1/user-profile")
        self.assertEqual(code, 200)
        self.assertTrue(snap["saved"])
        self.assertEqual(snap["profile"]["display_name"], "Ana")
        self.assertIn("Ana", snap["combined_preface"])
        self.assertIn("Jarvis", snap["combined_preface"])


if __name__ == "__main__":
    unittest.main()
