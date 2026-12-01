import json
import os
import stat
import subprocess
from pathlib import Path
from unittest.mock import patch

from jarvis_core.developer import DeveloperError, DeveloperMode, Git, git_environment
from jarvis_core.receipts import EffectState
from regression_helpers import OfflineCase, proposal

IDENTITY = {
    "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.org",
    "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@example.org",
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
}


def sh(*arguments, cwd):
    return subprocess.run(
        ["git", "-c", "commit.gpgsign=false", *arguments], cwd=cwd, check=True, capture_output=True,
        env={**os.environ, **IDENTITY}, stdin=subprocess.DEVNULL,
    ).stdout.decode().strip()


class DeveloperCase(OfflineCase):
    def setUp(self):
        super().setUp()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        sh("init", "-q", "-b", "main", cwd=self.repo)
        (self.repo / "app.py").write_text("print('v1')\n", encoding="utf-8")
        (self.repo / "README.md").write_text("# demo\n", encoding="utf-8")
        sh("add", ".", cwd=self.repo)
        sh("commit", "-q", "-m", "inicial", cwd=self.repo)
        self.base = sh("rev-parse", "HEAD", cwd=self.repo)
        self.data = self.root / "dados"
        self.data.mkdir()
        self.mode = DeveloperMode(self.data)

    def review(self, repository=None):
        return self.mode.prepare("prepare", {"repository": str(repository or self.repo)})

    def apply(self, review):
        return self.mode(
            proposal("developer", "apply", {"request_id": review["request_id"], "payload_hash": review["payload_hash"]})
        )


class PrepareTests(DeveloperCase):
    def test_review_describes_everything_and_changes_nothing(self):
        before = sh("branch", "--list", cwd=self.repo)
        review = self.review()
        preview = review["preview"]
        self.assertEqual((preview["base"], preview["current_branch"], preview["uncommitted"]), (self.base, "main", 0))
        self.assertTrue(preview["branch"].startswith("jarvis/dev-"))
        self.assertEqual(Path(preview["worktree"]).parent, self.data / "developer_worktrees")
        self.assertIn("filtros", preview["effect"])
        self.assertIn("Nada é enviado à rede", preview["effect"])
        self.assertFalse((self.data / "developer_worktrees").exists())
        self.assertEqual(sh("branch", "--list", cwd=self.repo), before)
        self.assertIn(preview["branch"], self.mode.summary(review))

    def test_bad_repositories_are_refused_with_safe_messages(self):
        plain = self.root / "plain"
        plain.mkdir()
        empty = self.root / "empty"
        empty.mkdir()
        sh("init", "-q", cwd=empty)
        bare = self.root / "bare.git"
        sh("init", "-q", "--bare", str(bare), cwd=self.root)
        sub = self.repo / "sub"
        sub.mkdir()
        link = self.root / "atalho"
        try:
            link.symlink_to(self.repo, target_is_directory=True)
        except OSError:
            link = None
        for value in ("relativo/repo", str(self.root / "nao-existe"), str(plain), str(empty), str(bare),
                      str(sub), *([str(link)] if link else []), "", "a\0b", "x" * 1100, 5, None):
            with self.assertRaises(DeveloperError, msg=repr(value)) as raised:
                self.mode.prepare("prepare", {"repository": value})
            self.assertNotIn(str(self.root), str(raised.exception))
        with self.assertRaises(DeveloperError):
            self.mode.prepare("other", {"repository": str(self.repo)})
        self.assertEqual(self.mode._pending, {})

    def test_the_copies_folder_cannot_live_inside_the_repository(self):
        inside = DeveloperMode(self.repo / "dados-dentro")
        with self.assertRaises(DeveloperError):
            inside.prepare("prepare", {"repository": str(self.repo)})

    def test_pending_reviews_are_limited_expire_and_can_be_discarded(self):
        first, _second = self.review(), self.review()
        with self.assertRaises(DeveloperError):
            self.review()
        self.mode.discard()
        self.assertEqual(self.apply(first).state, EffectState.FAILED)
        clock = [0.0]
        timed = DeveloperMode(self.data, clock=lambda: clock[0])
        review = timed.prepare("prepare", {"repository": str(self.repo)})
        clock[0] = 301
        self.assertEqual(
            timed(proposal("developer", "apply", {"request_id": review["request_id"], "payload_hash": review["payload_hash"]})).state,
            EffectState.FAILED,
        )

    def test_uncommitted_work_is_counted_for_the_review(self):
        (self.repo / "app.py").write_text("print('mudou')\n", encoding="utf-8")
        (self.repo / "novo.txt").write_text("x", encoding="utf-8")
        self.assertEqual(self.review()["preview"]["uncommitted"], 2)


class ApplyTests(DeveloperCase):
    def test_one_confirmation_creates_the_branch_and_the_copy_only(self):
        (self.repo / "app.py").write_text("print('editado no original')\n", encoding="utf-8")
        (self.repo / "rascunho.txt").write_text("nao copiar", encoding="utf-8")
        status_before = sh("status", "--porcelain", cwd=self.repo)
        review = self.review()
        receipt = self.apply(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertIs(receipt.evidence["state_verified"], True)
        preview = review["preview"]
        copy = Path(preview["worktree"])
        self.assertEqual(sh("rev-parse", "HEAD", cwd=copy), self.base)
        self.assertEqual(sh("symbolic-ref", "--short", "HEAD", cwd=copy), preview["branch"])
        self.assertEqual((copy / "app.py").read_text(encoding="utf-8"), "print('v1')\n")
        self.assertFalse((copy / "rascunho.txt").exists())
        self.assertEqual(sh("status", "--porcelain", cwd=self.repo), status_before, "original untouched")
        self.assertEqual(sh("symbolic-ref", "--short", "HEAD", cwd=self.repo), "main")
        self.assertEqual((self.repo / "app.py").read_text(encoding="utf-8"), "print('editado no original')\n")
        self.assertEqual(self.apply(review).state, EffectState.FAILED, "single use")
        status = self.mode.status()
        self.assertEqual(len(status["sessions"]), 1)
        session = status["sessions"][0]
        self.assertEqual((session["branch"], session["base"], session["available"]), (preview["branch"], self.base, True))
        self.assertEqual(status["invalid_records"], 0)

    def test_git_hooks_do_not_run(self):
        marker = self.root / "hook-ran"
        hook = self.repo / ".git" / "hooks" / "post-checkout"
        hook.write_text(f"#!/bin/sh\necho x > '{marker}'\n", encoding="utf-8")
        hook.chmod(hook.stat().st_mode | stat.S_IXUSR)
        self.assertEqual(self.apply(self.review()).state, EffectState.CONFIRMED)
        self.assertFalse(marker.exists())

    def test_a_repository_that_moved_on_after_the_review_creates_nothing(self):
        review = self.review()
        (self.repo / "app.py").write_text("print('v2')\n", encoding="utf-8")
        sh("commit", "-q", "-am", "segundo", cwd=self.repo)
        receipt = self.apply(review)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIs(receipt.evidence["execution_skipped"], True)
        self.assertFalse(Path(review["preview"]["worktree"]).exists())
        self.assertNotIn(review["preview"]["branch"], sh("branch", "--list", cwd=self.repo))

    def test_existing_folder_or_branch_and_tampered_reviews_are_refused(self):
        review = self.review()
        Path(review["preview"]["worktree"]).mkdir(parents=True)
        self.assertEqual(self.apply(review).state, EffectState.FAILED)
        review = self.review()
        sh("branch", review["preview"]["branch"], cwd=self.repo)
        self.assertEqual(self.apply(review).state, EffectState.FAILED)
        review = self.review()
        for parameters in (
            {"request_id": review["request_id"], "payload_hash": "0" * 64},
            {"request_id": "inexistente", "payload_hash": review["payload_hash"]},
            {"request_id": review["request_id"]},
            {},
        ):
            self.assertEqual(self.mode(proposal("developer", "apply", parameters)).state, EffectState.FAILED)
        self.assertEqual(self.mode(proposal("telegram", "apply", {})).state, EffectState.FAILED)
        self.assertEqual(self.mode(proposal("developer", "other", {})).state, EffectState.FAILED)

    def test_an_interrupted_creation_is_uncertain_and_never_retried(self):
        review = self.review()

        class Failing(Git):
            def run(self, repository, *arguments, **kwargs):
                if "worktree" in arguments:
                    raise DeveloperError("O Git excedeu o prazo")
                return super().run(repository, *arguments, **kwargs)

        mode = DeveloperMode(self.data, git=Failing())
        mode._pending = self.mode._pending
        receipt = self.apply_with(mode, review)
        self.assertEqual(receipt.state, EffectState.UNCERTAIN)
        self.assertIn("git worktree list", receipt.message)
        self.assertEqual(self.apply_with(mode, review).state, EffectState.FAILED)

    def apply_with(self, mode, review):
        return mode(proposal("developer", "apply", {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}))


class StatusAndEnvironmentTests(DeveloperCase):
    def test_invalid_session_records_are_counted_and_never_listed(self):
        self.apply(self.review())
        folder = self.data / "developer_worktrees" / "sessions"
        (folder / "aaaaaaaaaaaa.json").write_text("não é json", encoding="utf-8")
        valid = json.loads(next(p for p in folder.glob("*.json") if p.stem != "aaaaaaaaaaaa").read_text(encoding="utf-8"))
        (folder / "bbbbbbbbbbbb.json").write_text(json.dumps({**valid, "id": "bbbbbbbbbbbb"}), encoding="utf-8")  # branch mismatch
        (folder / "cccccccccccc.json").write_text(json.dumps({**valid, "id": "cccccccccccc", "extra": 1}), encoding="utf-8")
        status = self.mode.status()
        self.assertEqual(len(status["sessions"]), 1)
        self.assertEqual(status["invalid_records"], 3)

    def test_git_gets_no_credentials_hooks_or_user_configuration(self):
        secrets = {"GH_TOKEN": "g", "GITHUB_TOKEN": "g", "OPENAI_API_KEY": "o", "SSH_AUTH_SOCK": "/s", "HOME": "/h"}
        with patch.dict(os.environ, secrets):
            environment = git_environment()
        for name in secrets:
            self.assertNotIn(name, environment)
        self.assertEqual(environment["GIT_CONFIG_GLOBAL"], os.devnull)
        self.assertEqual(environment["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(environment["GIT_TERMINAL_PROMPT"], "0")

    def test_a_missing_git_is_reported_without_crashing(self):
        with patch("jarvis_core.developer.shutil.which", return_value=None):
            mode = DeveloperMode(self.data)
            status = mode.status()
            self.assertFalse(status["git_ready"])
            self.assertIn("Git não encontrado", status["message"])
            with self.assertRaises(DeveloperError):
                mode.prepare("prepare", {"repository": str(self.repo)})
