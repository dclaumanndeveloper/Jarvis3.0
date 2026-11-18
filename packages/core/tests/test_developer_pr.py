import json

from jarvis_core import developer_publish as publish
from jarvis_core.developer import DeveloperError
from jarvis_core.receipts import EffectState
from regression_helpers import proposal
from test_developer import sh
from test_developer_publish import LocalPublisher, PublishCase

PR_URL = "https://github.com/local/remoto/pull/7"


class FakeGh(LocalPublisher):
    """Stands in for the GitHub CLI; records every call and never touches the network."""

    def __init__(self, head):
        self.calls = []
        self.head = head
        self.listing = (0, "[]")
        self.create = (0, PR_URL)
        self.view = None
        self.fail_create = None
        self.rollup = (0, json.dumps({"statusCheckRollup": [
            {"__typename": "CheckRun", "name": "core", "status": "COMPLETED", "conclusion": "SUCCESS",
             "detailsUrl": "https://github.com/local/remoto/actions/runs/1"},
        ]}))

    def gh(self, arguments, *, stdin=None):
        self.calls.append((list(arguments), stdin))
        if arguments[:2] == ["pr", "list"]:
            return self.listing
        if arguments[:2] == ["pr", "create"]:
            if self.fail_create:
                raise self.fail_create
            return self.create
        if arguments[:2] == ["pr", "view"]:
            if "statusCheckRollup" in arguments:
                return self.rollup
            if self.view is not None:
                return self.view
            return 0, json.dumps({
                "isDraft": True, "headRefName": self.branch, "headRefOid": self.head,
                "baseRefName": "main", "state": "OPEN",
            })
        raise AssertionError(arguments)

    def created(self):
        return [call for call in self.calls if call[0][:2] == ["pr", "create"]]


class PRCase(PublishCase):
    def setUp(self):
        super().setUp()
        self.head = self.commit_something()
        self.assertEqual(self.run_push(self.review_push()).state, EffectState.CONFIRMED)
        self.fake = FakeGh(self.head)
        self.fake.branch = self.branch
        self.mode._publisher = self.fake

    def review_pr(self, **kwargs):
        values = {"session_id": self.session["id"], "base": "main", "title": "Ajusta o app", "body": "Corpo\n\n- item"}
        values.update(kwargs)
        return self.mode.prepare("prepare_pr", values)

    def run_pr(self, review):
        return self.mode(
            proposal("developer", "pr", {"request_id": review["request_id"], "payload_hash": review["payload_hash"]})
        )


class ReviewTests(PRCase):
    def test_review_shows_everything_and_creates_nothing(self):
        review = self.review_pr()
        preview = review["preview"]
        self.assertEqual((preview["base"], preview["title"], preview["remote"]), ("main", "Ajusta o app", "local/remoto"))
        self.assertEqual(preview["body"], "Corpo\n\n- item")
        self.assertIn("RASCUNHO", preview["effect"])
        self.assertIn("nunca o marca como pronto", preview["effect"])
        self.assertEqual(self.fake.calls, [])
        keys = {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}
        self.assertEqual(self.mode.action(keys), "pr")
        self.assertIn("RASCUNHO", self.mode.summary(keys))

    def test_invalid_fields_are_refused(self):
        for kwargs in (
            {"base": ""}, {"base": "-x"}, {"base": "a..b"}, {"base": "x y"}, {"base": "a//b"}, {"base": "main.lock"},
            {"base": "main/"}, {"base": 5}, {"base": self.branch},
            {"title": ""}, {"title": "   "}, {"title": "x" * 121}, {"title": "a\nb"}, {"title": "a\x00b"}, {"title": 5},
            {"body": "x" * 4001}, {"body": "a\0b"}, {"body": 5},
        ):
            with self.assertRaises(DeveloperError, msg=str(kwargs)[:40]):
                self.review_pr(**kwargs)

    def test_a_branch_without_own_commits_cannot_get_a_pr(self):
        sh("reset", "-q", "--hard", self.base, cwd=self.copy)
        with self.assertRaises(DeveloperError):
            self.review_pr()


class OpenTests(PRCase):
    def test_single_confirmation_creates_only_a_verified_draft(self):
        review = self.review_pr()
        receipt = self.run_pr(review)
        self.assertEqual(receipt.state, EffectState.CONFIRMED, receipt.message)
        self.assertEqual(receipt.evidence["pr_url"], PR_URL)
        (args, stdin), = self.fake.created()
        self.assertEqual(
            args,
            ["pr", "create", "--draft", "--repo", "local/remoto", "--head", self.branch, "--base", "main",
             "--title", "Ajusta o app", "--body-file", "-"],
        )
        self.assertEqual(stdin, "Corpo\n\n- item".encode())
        self.assertNotIn("--web", args)
        self.assertEqual([c[0][:2] for c in self.fake.calls], [["pr", "list"], ["pr", "create"], ["pr", "view"]])
        self.assertEqual(self.run_pr(review).state, EffectState.FAILED)
        self.assertEqual(len(self.fake.created()), 1)

    def test_the_branch_must_already_be_published_at_this_commit(self):
        sh("branch", "-D", self.branch, cwd=self.bare)
        receipt = self.run_pr(self.review_pr())
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertTrue(receipt.evidence.get("execution_skipped"))
        self.assertEqual(self.fake.created(), [])

    def test_an_existing_pr_or_an_unverifiable_listing_blocks_creation(self):
        self.fake.listing = (0, json.dumps([{"number": 3}]))
        self.assertEqual(self.run_pr(self.review_pr()).state, EffectState.FAILED)
        self.fake.listing = (1, "")
        self.assertEqual(self.run_pr(self.review_pr()).state, EffectState.FAILED)
        self.fake.listing = (0, "no json")
        self.assertEqual(self.run_pr(self.review_pr()).state, EffectState.FAILED)
        self.assertEqual(self.fake.created(), [])

    def test_changes_after_review_create_nothing(self):
        review = self.review_pr()
        self.commit_something("depois.py")
        self.assertEqual(self.run_pr(review).state, EffectState.FAILED)
        review = self.review_pr()
        sh("remote", "set-url", "origin", str(self.root), cwd=self.repo)
        self.assertEqual(self.run_pr(review).state, EffectState.FAILED)
        self.assertEqual(self.fake.created(), [])

    def test_a_refused_creation_is_failed_but_a_doubtful_one_is_uncertain(self):
        self.fake.create = (1, "")
        self.assertEqual(self.run_pr(self.review_pr()).state, EffectState.FAILED)
        self.fake.create = (1, PR_URL)
        self.assertEqual(self.run_pr(self.review_pr()).state, EffectState.UNCERTAIN)
        self.fake.create = (0, "")
        self.assertEqual(self.run_pr(self.review_pr()).state, EffectState.UNCERTAIN)
        self.fake.create = (0, "https://github.com/outro/dono/pull/9")
        self.assertEqual(self.run_pr(self.review_pr()).state, EffectState.UNCERTAIN)
        self.fake.fail_create = publish.PublishError("tempo esgotado")
        receipt = self.run_pr(self.review_pr())
        self.assertEqual(receipt.state, EffectState.UNCERTAIN)
        self.assertIn("Sem nova tentativa", receipt.message)

    def test_a_pr_that_is_not_a_verified_draft_is_uncertain_not_confirmed(self):
        for view in (
            {"isDraft": False, "headRefName": self.branch, "headRefOid": self.head, "baseRefName": "main", "state": "OPEN"},
            {"isDraft": True, "headRefName": self.branch, "headRefOid": "0" * 40, "baseRefName": "main", "state": "OPEN"},
            {"isDraft": True, "headRefName": self.branch, "headRefOid": self.head, "baseRefName": "dev", "state": "OPEN"},
            {"isDraft": True, "headRefName": self.branch, "headRefOid": self.head, "baseRefName": "main", "state": "CLOSED"},
        ):
            self.fake.view = (0, json.dumps(view))
            receipt = self.run_pr(self.review_pr())
            self.assertEqual(receipt.state, EffectState.UNCERTAIN, msg=str(view))
            self.assertEqual(receipt.evidence["pr_url"], PR_URL)
        self.fake.view = (1, "")
        self.assertEqual(self.run_pr(self.review_pr()).state, EffectState.UNCERTAIN)


class HelpersTests(PRCase):
    def test_pr_urls_and_field_cleaners(self):
        self.assertTrue(publish.PR_URL.search("x\n" + PR_URL))
        for text in ("https://github.com/a/b/issues/1", "http://github.com/a/b/pull/1", "https://github.com/a/b/pull/x"):
            self.assertIsNone(publish.PR_URL.search(text))
        self.assertEqual(publish.clean_base("feature/x-1.2"), "feature/x-1.2")
        self.assertEqual(publish.clean_body(None), "")
        self.assertEqual(publish.clean_body("a\r\nb"), "a\nb")
