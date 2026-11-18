import shutil
from pathlib import Path

from jarvis_core.developer import DeveloperError, DeveloperMode
from jarvis_core.receipts import EffectState
from regression_helpers import proposal
from test_developer import DeveloperCase, sh


class RemoveCase(DeveloperCase):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.apply(self.review()).state, EffectState.CONFIRMED)
        self.session = self.mode.status()["sessions"][0]
        self.copy = Path(self.session["worktree"])
        self.branch = self.session["branch"]
        self.record = self.data / "developer_worktrees" / "sessions" / (self.session["id"] + ".json")

    def review_remove(self):
        return self.mode.prepare("prepare_remove", {"session_id": self.session["id"]})

    def run_remove(self, review):
        return self.mode(
            proposal("developer", "remove", {"request_id": review["request_id"], "payload_hash": review["payload_hash"]})
        )

    def commit_in_copy(self, name="novo.py"):
        (self.copy / name).write_text("x = 1\n", encoding="utf-8")
        sh("add", name, cwd=self.copy)
        sh("commit", "-q", "-m", "trabalho", cwd=self.copy)
        return sh("rev-parse", "HEAD", cwd=self.copy)

    def branches(self):
        return sh("branch", "--list", self.branch, cwd=self.repo)


class ReviewTests(RemoveCase):
    def test_review_describes_the_loss_and_changes_nothing(self):
        (self.repo / ".gitignore").write_text("*.log\n", encoding="utf-8")
        sh("add", ".gitignore", cwd=self.repo)
        sh("commit", "-q", "-m", "ignore", cwd=self.repo)
        (self.copy / ".gitignore").write_text("*.log\n", encoding="utf-8")  # copy is at the old base: add it there
        sh("add", ".gitignore", cwd=self.copy)
        sh("commit", "-q", "-m", "ignore na copia", cwd=self.copy)
        (self.copy / "saida.log").write_text("x", encoding="utf-8")
        review = self.review_remove()
        preview = review["preview"]
        self.assertEqual(preview["ignored"], ["saida.log"])
        self.assertEqual(preview["ignored_total"], 1)
        self.assertEqual([c["subject"] for c in preview["commits"]], ["ignore na copia"])
        self.assertIn("APAGA", preview["effect"])
        self.assertIn("lixeira", preview["effect"])
        self.assertTrue(self.copy.exists() and self.record.exists() and self.branches())
        keys = {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}
        self.assertEqual(self.mode.action(keys), "remove")
        self.assertIn("REMOVER", self.mode.summary(keys))

    def test_uncommitted_work_is_never_discarded(self):
        (self.copy / "app.py").write_text("print('v2')\n", encoding="utf-8")
        with self.assertRaises(DeveloperError):
            self.review_remove()
        sh("checkout", "--", "app.py", cwd=self.copy)
        (self.copy / "novo.txt").write_text("x", encoding="utf-8")
        with self.assertRaises(DeveloperError):
            self.review_remove()
        self.assertTrue((self.copy / "novo.txt").exists())

    def test_unknown_or_broken_sessions_are_refused(self):
        with self.assertRaises(DeveloperError):
            self.mode.prepare("prepare_remove", {"session_id": "0" * 12})
        sh("checkout", "-q", "-b", "outra", cwd=self.copy)
        with self.assertRaises(DeveloperError):
            self.review_remove()


class RemoveTests(RemoveCase):
    def test_single_confirmation_removes_the_copy_the_record_and_a_merged_branch(self):
        review = self.review_remove()
        receipt = self.run_remove(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        self.assertFalse(self.copy.exists())
        self.assertFalse(self.record.exists())
        self.assertEqual(self.branches(), "")
        self.assertNotIn(str(self.copy), sh("worktree", "list", "--porcelain", cwd=self.repo))
        self.assertFalse(receipt.evidence["branch_kept"])
        self.assertEqual(self.mode.status()["sessions"], [])
        self.assertEqual(self.run_remove(review).state, EffectState.FAILED)
        self.assertEqual((self.repo / "app.py").read_text(encoding="utf-8"), "print('v1')\n")

    def test_a_branch_with_unmerged_commits_is_kept_with_its_commits(self):
        head = self.commit_in_copy()
        receipt = self.run_remove(self.review_remove())
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        self.assertTrue(receipt.evidence["branch_kept"])
        self.assertIn("mantida", receipt.message)
        self.assertFalse(self.copy.exists())
        self.assertEqual(sh("rev-parse", self.branch, cwd=self.repo), head, "the work is still in the repository")

    def test_ignored_files_are_listed_then_deleted(self):
        (self.copy / ".gitignore").write_text("*.log\n", encoding="utf-8")
        sh("add", ".gitignore", cwd=self.copy)
        sh("commit", "-q", "-m", "ignore", cwd=self.copy)
        (self.copy / "saida.log").write_text("x", encoding="utf-8")
        review = self.review_remove()
        self.assertEqual(review["preview"]["ignored"], ["saida.log"])
        self.assertEqual(self.run_remove(review).state, EffectState.CONFIRMED)
        self.assertFalse(self.copy.exists())

    def test_changes_after_review_remove_nothing(self):
        review = self.review_remove()
        (self.copy / "novo.txt").write_text("trabalho novo", encoding="utf-8")
        receipt = self.run_remove(review)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertTrue(receipt.evidence.get("execution_skipped"))
        self.assertEqual((self.copy / "novo.txt").read_text(encoding="utf-8"), "trabalho novo")
        self.assertTrue(self.record.exists())

    def test_a_new_commit_or_new_ignored_file_after_review_removes_nothing(self):
        review = self.review_remove()
        self.commit_in_copy("depois.py")
        self.assertEqual(self.run_remove(review).state, EffectState.FAILED)
        (self.copy / ".gitignore").write_text("*.log\n", encoding="utf-8")
        sh("add", ".gitignore", cwd=self.copy)
        sh("commit", "-q", "-m", "ignore", cwd=self.copy)
        review = self.review_remove()
        (self.copy / "novo.log").write_text("x", encoding="utf-8")
        self.assertEqual(self.run_remove(review).state, EffectState.FAILED)
        self.assertTrue(self.copy.exists())

    def test_a_missing_original_repository_leaves_everything_in_place(self):
        review = self.review_remove()
        moved = self.root / "repo-movido"
        self.repo.rename(moved)
        receipt = self.run_remove(review)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertIn("manualmente", receipt.message)
        self.assertTrue(self.copy.exists() and self.record.exists())

    def test_a_locked_worktree_is_refused_by_git_and_nothing_changes(self):
        sh("worktree", "lock", str(self.copy), cwd=self.repo)
        receipt = self.run_remove(self.review_remove())
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertTrue(self.copy.exists() and self.record.exists() and self.branches())

    def test_a_swapped_in_symlink_is_never_followed(self):
        review = self.review_remove()
        keep = self.root / "importante"
        keep.mkdir()
        (keep / "dados.txt").write_text("nao apagar", encoding="utf-8")
        shutil.rmtree(self.copy)
        try:
            self.copy.symlink_to(keep, target_is_directory=True)
        except OSError:
            self.skipTest("links simbólicos indisponíveis")
        self.assertEqual(self.run_remove(review).state, EffectState.FAILED)
        self.assertEqual((keep / "dados.txt").read_text(encoding="utf-8"), "nao apagar")

    def test_reset_drops_the_review(self):
        review = self.review_remove()
        self.mode.reset()
        self.assertEqual(self.run_remove(review).state, EffectState.FAILED)
        self.assertTrue(self.copy.exists())
