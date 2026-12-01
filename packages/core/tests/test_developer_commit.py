import stat
from pathlib import Path

from jarvis_core import developer_commit as commit
from jarvis_core.developer import DeveloperError
from jarvis_core.receipts import EffectState
from regression_helpers import proposal
from test_developer import DeveloperCase, sh


class CommitCase(DeveloperCase):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.apply(self.review()).state, EffectState.CONFIRMED)
        self.session = self.mode.status()["sessions"][0]
        self.copy = Path(self.session["worktree"])

    def review_commit(self, message="Ajusta app", **kwargs):
        return self.mode.prepare("prepare_commit", {"session_id": self.session["id"], "message": message, **kwargs})

    def run_commit(self, review):
        return self.mode(
            proposal("developer", "commit", {"request_id": review["request_id"], "payload_hash": review["payload_hash"]})
        )

    def write(self, name, text="x = 1\n"):
        path = self.copy / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


class ReviewTests(CommitCase):
    def test_review_lists_files_and_diff_and_changes_nothing(self):
        self.write("app.py", "print('v2')\n")
        self.write("novo.py", "y = 2\n")
        (self.copy / "README.md").unlink()
        head = sh("rev-parse", "HEAD", cwd=self.copy)
        review = self.review_commit("Linha 1\n\nCorpo # com hash")
        preview = review["preview"]
        self.assertEqual(
            {(f["path"], f["status"]) for f in preview["files"]},
            {("app.py", "modificado"), ("novo.py", "novo"), ("README.md", "removido")},
        )
        self.assertIn("+print('v2')", preview["diff"])
        self.assertIn("+y = 2", preview["diff"])
        self.assertIn("--- /dev/null", preview["diff"])
        self.assertEqual(preview["author"], f"{commit.AUTHOR_NAME} <{commit.AUTHOR_EMAIL}>")
        self.assertIn("sem push", preview["effect"].lower())
        self.assertEqual(sh("rev-parse", "HEAD", cwd=self.copy), head)
        self.assertEqual(sh("diff", "--cached", "--name-only", cwd=self.copy), "")
        keys = {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}
        self.assertEqual(self.mode.action(keys), "commit")
        self.assertIn("commit local", self.mode.summary(keys))

    def test_nothing_to_commit_and_bad_messages_are_refused(self):
        with self.assertRaises(ValueError):
            self.review_commit()
        self.write("app.py", "print('v2')\n")
        for message in ("", "   ", "x" * 101, "ok\n" + "y" * 2000, "a\0b", "a\x01b", 5):
            with self.assertRaises(ValueError, msg=repr(message)[:20]):
                self.review_commit(message)

    def test_dangerous_content_is_refused(self):
        self.write("app.py", "print('v2')\n")
        cases = {
            ".env": "A=1\n", "cfg/.env.local": "A=1\n", "chave.pem": "x", "id_rsa": "x",
            "credentials.json": "{}", "bin.dat": None,
        }
        for name, text in cases.items():
            target = self.copy / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if text is None:
                target.write_bytes(b"\xff\x00\x01")
            else:
                target.write_text(text, encoding="utf-8")
            with self.assertRaises(ValueError, msg=name):
                self.review_commit()
            target.unlink()
        big = self.copy / "grande.txt"
        big.write_text("a" * 1_000_001, encoding="utf-8")
        with self.assertRaises(ValueError):
            self.review_commit()
        big.unlink()
        (self.copy / "latin.txt").write_bytes("café".encode("latin-1"))
        with self.assertRaises(ValueError):
            self.review_commit()

    def test_symlinks_nested_repos_and_oversized_reviews_are_refused(self):
        self.write("app.py", "print('v2')\n")
        link = self.copy / "atalho.txt"
        try:
            link.symlink_to(self.copy / "app.py")
        except OSError:
            link = None
        if link:
            with self.assertRaises(ValueError):
                self.review_commit()
            link.unlink()
        nested = self.copy / "aninhado"
        nested.mkdir()
        sh("init", "-q", cwd=nested)
        (nested / "a.txt").write_text("a", encoding="utf-8")
        sh("add", ".", cwd=nested)
        sh("commit", "-q", "-m", "x", cwd=nested)
        with self.assertRaises(ValueError):
            self.review_commit()
        import shutil

        def make_writable_and_retry(function, path, exc):
            import os
            import stat
            os.chmod(path, stat.S_IWRITE)
            function(path)

        shutil.rmtree(nested, onexc=make_writable_and_retry)
        for index in range(51):
            self.write(f"m/{index}.txt", "a\n")
        with self.assertRaises(ValueError):
            self.review_commit()
        shutil.rmtree(self.copy / "m")
        self.write("enorme.txt", "linha\n" * 15000)
        with self.assertRaises(ValueError):
            self.review_commit()

    def test_branch_switch_blocks_the_review(self):
        self.write("app.py", "print('v2')\n")
        sh("checkout", "-q", "-b", "outra", cwd=self.copy)
        with self.assertRaises(DeveloperError):
            self.review_commit()


class CommitTests(CommitCase):
    def test_single_confirmation_commits_exactly_the_reviewed_files(self):
        self.write("app.py", "print('v2')\n")
        self.write("novo.py", "y = 2\n")
        (self.copy / "README.md").unlink()
        (self.copy / "ignorado.log").write_text("x", encoding="utf-8")
        (self.copy / ".gitignore").write_text("*.log\n", encoding="utf-8")
        message = "Titulo\n\n# linha que o git normal removeria\nfim"
        review = self.review_commit(message)
        receipt = self.run_commit(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        self.assertTrue(receipt.evidence["state_verified"])
        head = sh("rev-parse", "HEAD", cwd=self.copy)
        self.assertEqual(receipt.evidence["commit"], head)
        self.assertEqual(sh("rev-parse", "HEAD^", cwd=self.copy), self.base)
        self.assertEqual(sh("log", "-1", "--format=%B", cwd=self.copy).rstrip(), message)
        self.assertEqual(sh("log", "-1", "--format=%an <%ae>|%cn <%ce>", cwd=self.copy),
                         f"{commit.AUTHOR_NAME} <{commit.AUTHOR_EMAIL}>|{commit.AUTHOR_NAME} <{commit.AUTHOR_EMAIL}>")
        self.assertEqual(
            set(sh("show", "--name-status", "--format=", "HEAD", cwd=self.copy).splitlines()),
            {"M\tapp.py", "A\tnovo.py", "D\tREADME.md", "A\t.gitignore"},
        )
        self.assertEqual(sh("status", "--porcelain", cwd=self.copy), "")
        self.assertTrue((self.copy / "ignorado.log").exists())
        self.assertEqual(sh("rev-parse", "HEAD", cwd=self.repo), self.base)
        self.assertEqual((self.repo / "app.py").read_text(encoding="utf-8"), "print('v1')\n")
        status = self.mode.status()
        self.assertEqual(status["commits"][0]["commit"], head)
        self.assertEqual(status["commits"][0]["subject"], "Titulo")
        self.assertEqual(self.run_commit(review).state, EffectState.FAILED)

    def test_already_staged_changes_are_included_and_hooks_do_not_run(self):
        marker = self.root / "hook-rodou"
        hook = self.repo / ".git" / "hooks" / "pre-commit"
        hook.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 1\n", encoding="utf-8")
        hook.chmod(hook.stat().st_mode | stat.S_IXUSR)
        self.write("app.py", "print('v2')\n")
        sh("add", "app.py", cwd=self.copy)
        receipt = self.run_commit(self.review_commit())
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        self.assertFalse(marker.exists(), "repository hooks must not run")

    def test_changes_after_review_commit_nothing(self):
        self.write("app.py", "print('v2')\n")
        review = self.review_commit()
        self.write("app.py", "print('v3')\n")
        receipt = self.run_commit(review)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertTrue(receipt.evidence.get("execution_skipped"))
        self.assertEqual(sh("rev-parse", "HEAD", cwd=self.copy), self.base)
        self.assertEqual(sh("diff", "--cached", "--name-only", cwd=self.copy), "")

    def test_new_file_after_review_commits_nothing(self):
        self.write("app.py", "print('v2')\n")
        review = self.review_commit()
        self.write("extra.py", "z = 3\n")
        self.assertEqual(self.run_commit(review).state, EffectState.FAILED)
        self.assertEqual(sh("rev-parse", "HEAD", cwd=self.copy), self.base)

    def test_git_refusing_the_commit_is_failed_and_unstages(self):
        self.write("app.py", "print('v2')\n")
        review = self.review_commit()
        git = self.mode.git
        real = git._execute

        def refuse(repository, arguments, timeout, allow):
            if "commit" in arguments:
                raise DeveloperError("O Git recusou a operação; nada foi alterado pelo Jarvis.")
            return real(repository, arguments, timeout, allow)

        git._execute = refuse
        try:
            receipt = self.run_commit(review)
        finally:
            git._execute = real
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertEqual(sh("diff", "--cached", "--name-only", cwd=self.copy), "", "the index is restored")
        self.assertEqual(sh("rev-parse", "HEAD", cwd=self.copy), self.base)
        self.assertEqual((self.copy / "app.py").read_text(encoding="utf-8"), "print('v2')\n")

    def test_interrupted_commit_that_advanced_head_is_uncertain(self):
        self.write("app.py", "print('v2')\n")
        review = self.review_commit()
        git = self.mode.git
        real = git._execute

        def timeout_after(repository, arguments, timeout, allow):
            result = real(repository, arguments, timeout, allow)
            if "commit" in arguments:
                raise DeveloperError("O Git excedeu o prazo e foi encerrado; confira antes de repetir.")
            return result

        git._execute = timeout_after
        try:
            receipt = self.run_commit(review)
        finally:
            git._execute = real
        self.assertEqual(receipt.state, EffectState.UNCERTAIN)
        self.assertEqual(self.run_commit(review).state, EffectState.FAILED)

    def test_branch_switch_after_review_commits_nothing(self):
        self.write("app.py", "print('v2')\n")
        review = self.review_commit()
        sh("checkout", "-q", "-b", "outra", cwd=self.copy)
        self.assertEqual(self.run_commit(review).state, EffectState.FAILED)
        self.assertEqual(sh("rev-parse", "HEAD", cwd=self.copy), self.base)

    def test_action_and_kind_must_match_and_reset_clears_history(self):
        self.write("app.py", "print('v2')\n")
        review = self.review_commit()
        receipt = self.mode(proposal("developer", "run_tests", {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}))
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertEqual(sh("rev-parse", "HEAD", cwd=self.copy), self.base, "a mismatched action commits nothing")
        # The mismatch does not consume the review: the matching action still works, once.
        self.assertEqual(self.run_commit(review).state, EffectState.CONFIRMED)
        self.assertEqual(self.run_commit(review).state, EffectState.FAILED)
        self.assertEqual(len(self.mode.status()["commits"]), 1)
        self.mode.reset()
        self.assertEqual(self.mode.status()["commits"], [])
