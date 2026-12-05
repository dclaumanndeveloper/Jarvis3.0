"""The agent's read-only preflight must fail closed before an authorized merge."""
import contextlib
import io
import unittest
from unittest.mock import patch

from scripts import merge_readiness


class MergeReadinessTests(unittest.TestCase):
    def run_preflight(self, *, unresolved=False, pending=False, paginated=False, state="CLEAN",
                      drop=None, extra_windows=False):
        pr = {
            "headRefOid": "a" * 40, "state": "OPEN", "isDraft": False,
            "mergeStateStatus": state,
            "reviewThreads": {
                "nodes": [{"isResolved": not unresolved}],
                "pageInfo": {"hasNextPage": paginated},
            },
        }
        # A pull request runs the Linux matrix only; the Windows jobs run on main after the merge.
        platforms = ("ubuntu-24.04", "windows-2025") if extra_windows else ("ubuntu-24.04",)
        names = ["Agentic gate", "Plan verification matrix"] + [
            f"{scope} ({platform})"
            for scope in ("core", "frontend", "rust")
            for platform in platforms
        ]
        if drop:
            names.remove(drop)
        runs = [{"name": name, "status": "completed", "conclusion": "success"} for name in names]
        if pending:
            runs[0].update(status="in_progress", conclusion=None)
        responses = [
            {"owner": {"login": "fixture"}, "name": "fixture"},
            {"data": {"repository": {"pullRequest": pr}}},
            {"total_count": len(runs), "check_runs": runs},
        ]
        with patch.object(merge_readiness, "gh", side_effect=responses), \
                patch("sys.argv", ["merge_readiness.py", "1"]), \
                contextlib.redirect_stdout(io.StringIO()):
            return merge_readiness.main()

    def test_green_ci_and_resolved_threads_allow_preflight_without_external_approval(self):
        self.assertEqual(self.run_preflight(), 0)

    def test_unresolved_threads_block(self):
        self.assertEqual(self.run_preflight(unresolved=True), 1)

    def test_pending_gate_blocks(self):
        self.assertEqual(self.run_preflight(pending=True), 1)

    def test_incomplete_review_pagination_blocks(self):
        self.assertEqual(self.run_preflight(paginated=True), 1)

    def test_outdated_branch_blocks(self):
        self.assertEqual(self.run_preflight(state="BEHIND"), 1)

    def test_a_missing_linux_job_or_the_plan_blocks(self):
        self.assertEqual(self.run_preflight(drop="rust (ubuntu-24.04)"), 1)
        self.assertEqual(self.run_preflight(drop="Plan verification matrix"), 1)

    def test_windows_jobs_are_not_required_on_a_pull_request_but_do_not_hurt(self):
        self.assertEqual(self.run_preflight(extra_windows=True), 0)


if __name__ == "__main__":
    unittest.main()
