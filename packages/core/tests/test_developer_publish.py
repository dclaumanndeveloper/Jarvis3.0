import os
import stat
from pathlib import Path
from unittest.mock import patch

from jarvis_core import developer_publish as publish
from jarvis_core.developer import DeveloperError, DeveloperMode
from jarvis_core.receipts import EffectState
from regression_helpers import proposal
from test_developer import DeveloperCase, sh


class LocalPublisher(publish.Publisher):
    """Lenient policy for a local bare repository; the strict policy is tested separately."""

    def check_remote(self, url):
        if not isinstance(url, str) or not Path(url).is_dir():
            raise publish.PublishError("O remoto 'origin' não é válido.")
        return url, "local", "remoto"

    def git_args(self):
        return []

    def env(self):
        return {}


class PublishCase(DeveloperCase):
    def setUp(self):
        super().setUp()
        self.bare = self.root / "remoto.git"
        sh("init", "-q", "--bare", str(self.bare), cwd=self.root)
        sh("remote", "add", "origin", str(self.bare), cwd=self.repo)
        self.mode = DeveloperMode(self.data, publisher=LocalPublisher())
        self.assertEqual(self.apply(self.review()).state, EffectState.CONFIRMED)
        self.session = self.mode.status()["sessions"][0]
        self.copy = Path(self.session["worktree"])
        self.branch = self.session["branch"]

    def commit_something(self, name="novo.py", text="x = 1\n"):
        (self.copy / name).write_text(text, encoding="utf-8")
        sh("add", name, cwd=self.copy)
        sh("commit", "-q", "-m", "mudanca", cwd=self.copy)
        return sh("rev-parse", "HEAD", cwd=self.copy)

    def review_push(self):
        return self.mode.prepare("prepare_push", {"session_id": self.session["id"]})

    def run_push(self, review):
        return self.mode(
            proposal("developer", "push", {"request_id": review["request_id"], "payload_hash": review["payload_hash"]})
        )

    def remote_branches(self):
        return sh("branch", "--list", cwd=self.bare)


class ReviewTests(PublishCase):
    def test_review_lists_commits_and_publishes_nothing(self):
        head = self.commit_something()
        review = self.review_push()
        preview = review["preview"]
        self.assertEqual(preview["head"], head)
        self.assertEqual([c["subject"] for c in preview["commits"]], ["mudanca"])
        self.assertIn("novo.py", preview["stat"])
        self.assertIn("ENVIA", preview["effect"])
        self.assertIn("Sem force", preview["effect"])
        self.assertEqual(self.remote_branches(), "")
        keys = {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}
        self.assertEqual(self.mode.action(keys), "push")
        self.assertIn("ENVIAR", self.mode.summary(keys))

    def test_refused_without_commits_or_with_dirty_tree_or_no_origin(self):
        with self.assertRaises(DeveloperError):
            self.review_push()
        self.commit_something()
        (self.copy / "sujo.txt").write_text("x", encoding="utf-8")
        with self.assertRaises(DeveloperError):
            self.review_push()
        (self.copy / "sujo.txt").unlink()
        sh("remote", "remove", "origin", cwd=self.repo)
        with self.assertRaises(DeveloperError):
            self.review_push()

    def test_the_branch_must_still_be_the_sessions(self):
        self.commit_something()
        sh("checkout", "-q", "-b", "outra", cwd=self.copy)
        with self.assertRaises(DeveloperError):
            self.review_push()


class PushTests(PublishCase):
    def test_single_confirmation_pushes_the_exact_commit_and_nothing_else(self):
        head = self.commit_something()
        marker = self.root / "hook-rodou"
        hook = self.repo / ".git" / "hooks" / "pre-push"
        hook.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 1\n", encoding="utf-8")
        hook.chmod(hook.stat().st_mode | stat.S_IXUSR)
        review = self.review_push()
        receipt = self.run_push(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        self.assertEqual(receipt.evidence["remote_head"], head)
        self.assertEqual(sh("rev-parse", self.branch, cwd=self.bare), head)
        self.assertEqual(sh("branch", "--list", cwd=self.bare).split(), [self.branch])
        self.assertFalse(marker.exists(), "hooks must not run")
        self.assertEqual(self.run_push(review).state, EffectState.FAILED)

    def test_changes_after_review_send_nothing(self):
        self.commit_something()
        review = self.review_push()
        self.commit_something("outro.py")
        receipt = self.run_push(review)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertTrue(receipt.evidence.get("execution_skipped"))
        self.assertEqual(self.remote_branches(), "")

    def test_dirty_tree_or_changed_origin_after_review_send_nothing(self):
        self.commit_something()
        review = self.review_push()
        (self.copy / "sujo.txt").write_text("x", encoding="utf-8")
        self.assertEqual(self.run_push(review).state, EffectState.FAILED)
        (self.copy / "sujo.txt").unlink()
        review = self.review_push()
        other = self.root / "outro.git"
        sh("init", "-q", "--bare", str(other), cwd=self.root)
        sh("remote", "set-url", "origin", str(other), cwd=self.repo)
        self.assertEqual(self.run_push(review).state, EffectState.FAILED)
        self.assertEqual(self.remote_branches(), "")
        self.assertEqual(sh("branch", "--list", cwd=other), "")

    def test_an_existing_remote_branch_is_never_overwritten(self):
        head = self.commit_something()
        review = self.review_push()
        sh("push", str(self.bare), f"{self.base}:refs/heads/{self.branch}", cwd=self.repo)
        receipt = self.run_push(review)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIn("já existe", receipt.message)
        self.assertEqual(sh("rev-parse", self.branch, cwd=self.bare), self.base)
        self.assertNotEqual(head, self.base)

    def test_a_rejected_push_is_failed_and_leaves_no_branch(self):
        if os.name == "nt":
            self.skipTest("hook de teste usa sh")
        self.commit_something()
        review = self.review_push()
        hook = self.bare / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        hook.chmod(hook.stat().st_mode | stat.S_IXUSR)
        receipt = self.run_push(review)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertEqual(self.remote_branches(), "")

    def test_unverifiable_result_is_uncertain_and_never_retried(self):
        head = self.commit_something()
        review = self.review_push()
        git = self.mode.git
        real = git._execute
        calls = []

        def flaky(repository, arguments, timeout, allow, env_extra=None):
            if "ls-remote" in arguments:
                calls.append(1)
                if len(calls) > 1:
                    raise DeveloperError("O Git excedeu o prazo e foi encerrado; confira antes de repetir.")
            return real(repository, arguments, timeout, allow, env_extra)

        git._execute = flaky
        try:
            receipt = self.run_push(review)
        finally:
            git._execute = real
        self.assertEqual(receipt.state, EffectState.UNCERTAIN)
        self.assertEqual(sh("rev-parse", self.branch, cwd=self.bare), head)
        self.assertEqual(self.run_push(review).state, EffectState.FAILED)

    def test_reset_drops_the_review(self):
        self.commit_something()
        review = self.review_push()
        self.mode.reset()
        self.assertEqual(self.run_push(review).state, EffectState.FAILED)
        self.assertEqual(self.remote_branches(), "")


class StrictPolicyTests(PublishCase):
    def test_only_https_github_remotes_are_accepted(self):
        policy = publish.Publisher()
        ok = {
            "https://github.com/dono/repo": "https://github.com/dono/repo.git",
            "https://github.com/dono/repo.git": "https://github.com/dono/repo.git",
            "https://github.com/Dono-1/meu_repo.v2": "https://github.com/Dono-1/meu_repo.v2.git",
        }
        for url, normalized in ok.items():
            self.assertEqual(policy.check_remote(url)[0], normalized)
        for url in (
            "git@github.com:dono/repo.git", "ssh://git@github.com/dono/repo", "http://github.com/dono/repo",
            "https://gitlab.com/dono/repo", "https://github.com.evil.com/dono/repo",
            "https://usuario:senha@github.com/dono/repo", "https://token@github.com/dono/repo",
            "https://github.com:8443/dono/repo", "https://github.com/dono/repo?x=1", "https://github.com/dono/repo#a",
            "https://github.com/dono/repo/extra", "https://github.com/dono", "https://github.com//repo",
            "https://github.com/dono/..", "https://github.com/dono/repo\n", "file:///tmp/x", "/tmp/x", "", None, 5,
        ):
            with self.assertRaises(publish.PublishError, msg=repr(url)):
                policy.check_remote(url)

    def test_credentials_come_only_from_the_gh_helper_and_the_command_is_restricted(self):
        policy = publish.Publisher()
        with patch("jarvis_core.developer_publish.shutil.which", return_value=None):
            with self.assertRaises(publish.PublishError):
                policy.git_args()
        with patch("jarvis_core.developer_publish.shutil.which", return_value="gh"):
            with self.assertRaises(publish.PublishError):
                policy.git_args()
        fake_gh = str(Path.cwd() / "gh dir" / "gh")
        with patch("jarvis_core.developer_publish.shutil.which", return_value=fake_gh):
            args = policy.git_args()
        self.assertIn("credential.helper=", args)
        self.assertIn('credential.helper=!"' + fake_gh.replace("\\", "/") + '" auth git-credential', args)
        self.assertIn("protocol.allow=never", args)
        self.assertIn("protocol.https.allow=always", args)
        self.assertIn("http.followRedirects=false", args)
        with patch.dict(os.environ, {"GH_TOKEN": "t", "GITHUB_TOKEN": "t", "HOME": "/h", "SECRET": "s"}):
            env = policy.env()
        self.assertEqual(env.get("HOME"), "/h")
        self.assertNotIn("GH_TOKEN", env)
        self.assertNotIn("GITHUB_TOKEN", env)
        self.assertNotIn("SECRET", env)

    def test_strict_policy_refuses_the_local_remote_at_review(self):
        self.commit_something()
        strict = DeveloperMode(self.data)
        with self.assertRaises(DeveloperError):
            strict.prepare("prepare_push", {"session_id": self.session["id"]})
