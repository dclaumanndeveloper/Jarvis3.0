import json
import subprocess
import sys
from pathlib import Path

from jarvis_core import profile_purge
from jarvis_core.ai_worker import service as ai_service
from jarvis_core.calendar_auth import CalendarVault
from jarvis_core.profile_purge import PurgeError, _Vault, purge_secrets
from jarvis_core.telegram_worker import service as telegram_service
from regression_helpers import OfflineCase
from test_calendar_auth import MemoryBackend
from test_calendar_providers import connection

PROFILE = "0123456789abcdef"


class Vault(MemoryBackend):
    """Memory vault with the failure modes a real one can show."""

    def __init__(self):
        super().__init__()
        self.refuse, self.sticky, self.calls = False, set(), []

    def delete_password(self, service, username):
        self.calls.append((service, username))
        if self.refuse:
            raise OSError("cofre bloqueado")
        if (service, username) in self.sticky:
            return  # the vault says ok but keeps the secret
        super().delete_password(service, username)


class PurgeCase(OfflineCase):
    def setUp(self):
        super().setUp()
        self.base = self.root / "dados"
        self.profile = self.base / "profiles" / PROFILE
        self.vault = Vault()
        self.other = self.base / "profiles" / "fedcba9876543210" / "projects" / "personal"
        self.other.mkdir(parents=True)

    def project(self, name, *, telegram=True, ai=("openai", "a" * 32), calendars=("google",)):
        workspace = self.profile / "projects" / name
        workspace.mkdir(parents=True, exist_ok=True)
        if telegram:
            self.vault.values[(telegram_service(workspace), "bot")] = '{"token":"x"}'
        if ai:
            provider, identifier = ai
            (workspace / "ai-providers.json").write_text(
                json.dumps({"version": 1, "default_id": "", "profiles": [{"provider": provider, "id": identifier, "name": "n"}]}),
                encoding="utf-8",
            )
            self.vault.values[(ai_service(str(workspace), {"provider": provider, "id": identifier}), "api-key")] = "sk-secreto"
        for provider in calendars:
            _Vault(workspace, self.vault).save(provider, connection(provider))
        return workspace

    def secrets_for(self, workspace):
        digest_names = {telegram_service(workspace), ai_service(str(workspace), {"provider": "openai", "id": "a" * 32}), CalendarVault(workspace).service}
        return [key for key in self.vault.values if any(key[0].startswith(name) for name in digest_names)]


class PurgeTests(PurgeCase):
    def test_removes_telegram_ai_and_calendar_secrets_of_every_project_and_nothing_else(self):
        first, second = self.project("personal"), self.project("p_abc", calendars=("google", "outlook"))
        keep = self.other
        self.vault.values[(telegram_service(keep), "bot")] = "outro-perfil"
        self.vault.values[("Jarvis3.Telegram.nao-e-nosso", "bot")] = "alheio"
        before = len(self.vault.values)
        self.assertGreater(before, 6)
        result = purge_secrets(self.profile, vault=self.vault)
        self.assertEqual(result["projects"], 2)
        self.assertGreaterEqual(result["secrets"], 6)
        self.assertEqual(self.secrets_for(first), [])
        self.assertEqual(self.secrets_for(second), [])
        self.assertEqual(
            sorted(self.vault.values), sorted([(telegram_service(keep), "bot"), ("Jarvis3.Telegram.nao-e-nosso", "bot")])
        )

    def test_is_idempotent_and_never_touches_the_disk(self):
        workspace = self.project("personal")
        files = sorted(p.relative_to(self.profile).as_posix() for p in self.profile.rglob("*"))
        purge_secrets(self.profile, vault=self.vault)
        again = purge_secrets(self.profile, vault=self.vault)
        self.assertEqual(again["secrets"], 0)
        self.assertEqual(sorted(p.relative_to(self.profile).as_posix() for p in self.profile.rglob("*")), files)
        self.assertEqual(self.secrets_for(workspace), [])

    def test_a_profile_with_no_projects_needs_no_vault(self):
        self.profile.mkdir(parents=True)
        result = purge_secrets(self.profile, vault=object())
        self.assertEqual(result, {"projects": 0, "secrets": 0})
        (self.profile / "projects").mkdir()
        self.assertEqual(purge_secrets(self.profile, vault=object()), {"projects": 0, "secrets": 0})

    def test_a_refusing_or_lying_vault_stops_with_a_safe_message(self):
        self.project("personal")
        self.vault.refuse = True
        with self.assertRaises(PurgeError) as raised:
            purge_secrets(self.profile, vault=self.vault)
        self.assertNotIn("bloqueado", str(raised.exception))
        self.assertNotIn(str(self.root), str(raised.exception))
        self.vault.refuse = False
        self.vault.sticky = {(telegram_service(self.profile / "projects" / "personal"), "bot")}
        with self.assertRaises(PurgeError) as raised:
            purge_secrets(self.profile, vault=self.vault)
        self.assertIn("não foi confirmada", str(raised.exception))

    def test_an_unavailable_vault_is_refused_before_anything_is_deleted(self):
        self.project("personal")
        from unittest.mock import patch

        with patch.object(CalendarVault, "backend", side_effect=ValueError("sem cofre")):
            with self.assertRaises(PurgeError) as raised:
                purge_secrets(self.profile)
        self.assertIn("nada foi apagado", str(raised.exception))
        self.assertTrue(self.vault.values)

    def test_unlistable_ai_keys_or_odd_folders_fail_closed(self):
        workspace = self.project("personal", ai=None)
        for broken in ("não é json", '{"profiles": 5}', '{"profiles": [{"provider": 1, "id": "x"}]}', '{"profiles": [{}]}', json.dumps({"profiles": [{"provider": "o", "id": "i"}] * 9})):
            (workspace / "ai-providers.json").write_text(broken, encoding="utf-8")
            with self.assertRaises(PurgeError, msg=broken):
                purge_secrets(self.profile, vault=self.vault)
        (workspace / "ai-providers.json").unlink()
        (self.profile / "projects" / "nome com espaço").mkdir()
        with self.assertRaises(PurgeError):
            purge_secrets(self.profile, vault=self.vault)

    def test_symlinks_and_bad_roots_are_refused(self):
        self.project("personal")
        link = self.root / "atalho"
        try:
            link.symlink_to(self.profile, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks unavailable")
        with self.assertRaises(PurgeError):
            purge_secrets(link, vault=self.vault)
        (self.profile / "projects" / "ligado").symlink_to(self.other.parent, target_is_directory=True)
        with self.assertRaises(PurgeError):
            purge_secrets(self.profile, vault=self.vault)
        for bad in (Path("relativo"), self.root / "nao-existe"):
            with self.assertRaises(PurgeError):
                purge_secrets(bad, vault=self.vault)


class WorkerTests(PurgeCase):
    def run_worker(self, request):
        source = Path(__file__).resolve().parents[1] / "src"
        completed = subprocess.run(
            [sys.executable, "-m", "jarvis_core.profile_purge"],
            input=json.dumps(request).encode(), capture_output=True, timeout=60,
            env={"PYTHONPATH": str(source), "PATH": ""},
        )
        return json.loads(completed.stdout)

    def test_the_worker_accepts_only_a_base_and_a_profile_id(self):
        self.profile.mkdir(parents=True)
        self.assertEqual(self.run_worker({"base": str(self.base), "id": PROFILE}), {"ok": True, "projects": 0, "secrets": 0})
        for request in (
            {"base": str(self.base), "id": "main"},
            {"base": str(self.base), "id": "../x"},
            {"base": str(self.base), "id": PROFILE.upper()},
            {"base": str(self.base)},
            {"base": str(self.base), "id": PROFILE, "extra": 1},
            {"base": 5, "id": PROFILE},
        ):
            output = self.run_worker(request)
            self.assertFalse(output["ok"], request)
            self.assertNotIn("Traceback", output["error"])
            self.assertNotIn(str(self.root), output["error"])
        self.assertTrue(self.profile.is_dir(), "the worker never removes folders")
