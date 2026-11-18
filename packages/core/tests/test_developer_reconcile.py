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
            [{"number": 7, "url": PR_URL, "state": "OPEN", "draft": True,
              "checks": {"overall": "success", "counts": {"success": 1, "failure": 0, "pending": 0, "neutral": 0},
                         "items": [{"name": "core", "state": "success", "url": "https://github.com/local/remoto/actions/runs/1"}],
                         "truncated": False}},
             {"number": None, "url": None, "state": None, "draft": False, "checks": None}],
        )
        self.assertEqual([c[0][:2] for c in self.fake.calls], [["pr", "list"], ["pr", "view"]])
        self.assertEqual(self.fake.calls[1][0][:3], ["pr", "view", "7"])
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


def _rollup(*entries):
    return 0, json.dumps({"statusCheckRollup": list(entries)})


def _run(name, status="COMPLETED", conclusion=None, url="https://github.com/local/remoto/actions/runs/2"):
    return {"__typename": "CheckRun", "name": name, "status": status, "conclusion": conclusion, "detailsUrl": url}


class ChecksTests(PRCase):
    def checks(self):
        remote = self.mode.prepare("reconcile", {"session_id": self.session["id"], "remote": True})["remote"]
        return remote, remote["pull_requests"][0]["checks"]

    def open_pr(self, number=7, state="OPEN"):
        self.fake.listing = (0, json.dumps([{"number": number, "url": PR_URL, "state": state, "isDraft": True}]))

    def test_checks_are_summarised_and_any_failure_wins(self):
        self.open_pr()
        self.fake.rollup = _rollup(
            _run("core (ubuntu)", conclusion="SUCCESS"),
            _run("core (windows)", conclusion="FAILURE"),
            _run("rust", status="IN_PROGRESS"),
            _run("docs", conclusion="SKIPPED"),
            _run("odd", conclusion="SOMETHING_NEW"),
            {"__typename": "StatusContext", "context": "ci/legado", "state": "ERROR", "targetUrl": "https://github.com/local/remoto/x"},
            {"__typename": "StatusContext", "context": "ci/outro", "state": "PENDING", "targetUrl": "https://evil.example/x"},
        )
        remote, checks = self.checks()
        self.assertEqual(remote["errors"], [])
        self.assertEqual(checks["overall"], "failure")
        self.assertEqual(checks["counts"], {"success": 1, "failure": 2, "pending": 3, "neutral": 1})
        states = {item["name"]: item["state"] for item in checks["items"]}
        self.assertEqual(states["odd"], "pending", "unknown conclusions are never reported as success")
        self.assertEqual(states["ci/legado"], "failure")
        self.assertIsNone(next(i for i in checks["items"] if i["name"] == "ci/outro")["url"], "only github.com links")

    def test_overall_pending_success_and_none(self):
        self.open_pr()
        self.fake.rollup = _rollup(_run("a", conclusion="SUCCESS"), _run("b", status="QUEUED"))
        self.assertEqual(self.checks()[1]["overall"], "pending")
        self.fake.rollup = _rollup(_run("a", conclusion="SUCCESS"), _run("b", conclusion="NEUTRAL"))
        self.assertEqual(self.checks()[1]["overall"], "success")
        self.fake.rollup = _rollup()
        self.assertEqual(self.checks()[1]["overall"], "none")

    def test_names_are_bounded_entries_without_names_are_skipped_and_the_list_is_capped(self):
        self.open_pr()
        self.fake.rollup = _rollup(
            _run("x" * 300, conclusion="SUCCESS"), _run("a\x00b\x1bc", conclusion="SUCCESS"),
            {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"}, "lixo", 5, None,
            *[_run(f"c{i}", conclusion="SUCCESS") for i in range(60)],
        )
        _, checks = self.checks()
        # Only the first 50 raw entries are read; 4 of them are invalid and skipped.
        self.assertEqual(len(checks["items"]), 46)
        self.assertTrue(checks["truncated"])
        self.assertEqual(len(checks["items"][0]["name"]), 100)
        self.assertEqual(checks["items"][1]["name"], "abc")

    def test_only_open_pull_requests_get_their_checks_read(self):
        for state in ("CLOSED", "MERGED"):
            self.open_pr(state=state)
            self.fake.calls.clear()
            _, checks = self.checks()
            self.assertIsNone(checks)
            self.assertEqual([c[0][:2] for c in self.fake.calls], [["pr", "list"]])

    def test_a_failing_read_is_reported_not_raised_and_never_shown_as_green(self):
        self.open_pr()
        for bad in ((1, ""), (0, "not json"), (0, json.dumps({"statusCheckRollup": "x"})), (0, json.dumps([1]))):
            self.fake.rollup = bad
            remote, checks = self.checks()
            self.assertIsNone(checks)
            self.assertTrue(any("checks do PR 7" in m for m in remote["errors"]), bad)

    def test_normalizer_rejects_non_lists(self):
        with self.assertRaises(ValueError):
            publish.normalize_checks({"a": 1})
        self.assertEqual(publish.normalize_checks([])["overall"], "none")
