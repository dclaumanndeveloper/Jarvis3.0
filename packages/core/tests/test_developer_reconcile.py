import json

from jarvis_core import developer_publish as publish
from jarvis_core.developer import DeveloperError, DeveloperMode
from jarvis_core.receipts import EffectState
from test_developer import sh
from test_developer_pr import PR_URL, FakeGh, PRCase


class ReconcileTests(PRCase):
    def reconcile(self, **kwargs):
        return self.mode.prepare("reconcile", {"session_id": self.session["id"], **kwargs})

    def snapshot(self):
        return (
            sh("rev-parse", "HEAD", cwd=self.copy),
            sh("status", "--porcelain", cwd=self.copy),
            sh("branch", "-a", cwd=self.repo),
            sh("branch", "--list", cwd=self.bare),
        )

    def test_local_check_touches_neither_the_network_nor_the_repository(self):
        before = self.snapshot()
        result = self.reconcile()
        self.assertEqual(result["head"], self.head)
        self.assertEqual((result["uncommitted"], result["commits_ahead"], result["branch"]), (0, 1, self.branch))
        self.assertIsNone(result["remote"])
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(self.snapshot(), before)

    def test_local_check_counts_pending_changes_and_new_commits(self):
        (self.copy / "sujo.txt").write_text("x", encoding="utf-8")
        self.commit_something("segundo.py")
        (self.copy / "sujo.txt").write_text("y", encoding="utf-8")
        result = self.reconcile()
        self.assertEqual((result["uncommitted"], result["commits_ahead"]), (1, 2))

    def test_remote_check_reports_branch_and_pull_requests_without_writing(self):
        self.fake.listing = (0, json.dumps([
            {"number": 7, "url": PR_URL, "state": "OPEN", "isDraft": True},
            {"number": "x", "url": "https://evil.example/pull/1", "state": "WEIRD", "isDraft": 1},
        ]))
        before = self.snapshot()
        remote = self.reconcile(remote=True)["remote"]
        self.assertEqual(remote["origin"], "local/remoto")
        self.assertEqual(remote["branch"], {"published": True, "head": self.head, "same_as_local": True})
        self.assertEqual(remote["errors"], [])
        self.assertEqual(
            remote["pull_requests"],
            [{"number": 7, "url": PR_URL, "state": "OPEN", "draft": True},
             {"number": None, "url": None, "state": None, "draft": False}],
        )
        self.assertEqual([c[0][:2] for c in self.fake.calls], [["pr", "list"]])
        self.assertEqual(self.snapshot(), before)

    def test_remote_check_sees_a_branch_that_differs_or_is_missing(self):
        self.commit_something("depois.py")
        branch = self.reconcile(remote=True)["remote"]["branch"]
        self.assertEqual((branch["published"], branch["same_as_local"], branch["head"]), (True, False, self.head))
        sh("branch", "-D", self.branch, cwd=self.bare)
        branch = self.reconcile(remote=True)["remote"]["branch"]
        self.assertEqual(branch, {"published": False, "head": None, "same_as_local": False})

    def test_remote_failures_are_reported_not_raised(self):
        self.fake.listing = (1, "")
        remote = self.reconcile(remote=True)["remote"]
        self.assertIsNone(remote["pull_requests"])
        self.assertTrue(any("PRs" in message for message in remote["errors"]))
        self.assertIsNotNone(remote["branch"])
        self.fake.listing = (0, "not json")
        self.assertIsNone(self.reconcile(remote=True)["remote"]["pull_requests"])
        original = self.fake.gh

        def broken(arguments, *, stdin=None):
            raise publish.PublishError("O GitHub CLI não foi encontrado.")

        self.fake.gh = broken
        try:
            self.assertIsNone(self.reconcile(remote=True)["remote"]["pull_requests"])
        finally:
            self.fake.gh = original

    def test_a_non_github_origin_is_reported_and_nothing_remote_is_called(self):
        strict = DeveloperMode(self.data)
        result = strict.prepare("reconcile", {"session_id": self.session["id"], "remote": True})
        self.assertIsNone(result["remote"]["origin"])
        self.assertTrue(result["remote"]["errors"])
        self.assertIsNone(result["remote"]["branch"])

    def test_remote_must_be_exactly_true_and_the_session_must_exist(self):
        for value in ("true", 1, "yes"):
            self.assertIsNone(self.reconcile(remote=value)["remote"])
        with self.assertRaises(DeveloperError):
            self.mode.prepare("reconcile", {"session_id": "0" * 12})
        with self.assertRaises(DeveloperError):
            self.mode.prepare("reconcile", {"session_id": None})
        self.assertEqual(self.fake.calls, [])

    def test_it_works_after_the_app_restarts_from_the_saved_session_alone(self):
        fresh = DeveloperMode(self.data, publisher=self.fake)
        self.assertEqual(fresh.status()["sessions"][0]["id"], self.session["id"])
        result = fresh.prepare("reconcile", {"session_id": self.session["id"], "remote": True})
        self.assertTrue(result["remote"]["branch"]["same_as_local"])
        self.assertEqual(result["commits_ahead"], 1)
        # nothing in memory (reviews, proposals, runs, commits) survives; the session file is enough.
        self.assertEqual((fresh.status()["runs"], fresh.status()["commits"], fresh.status()["proposals"]), ([], [], []))
