import os
import sys
import time
from pathlib import Path

from jarvis_core.developer import DeveloperError, DeveloperMode
from jarvis_core.receipts import EffectState
from regression_helpers import proposal
from test_developer import DeveloperCase, sh

STUB = (
    "import os, sys\n"
    "print('ARGS', sys.argv[1:])\n"
    "print('SECRET' , os.environ.get('JARVIS_TEST_SECRET'))\n"
    "print('CWD', os.getcwd())\n"
    "sys.exit({code})\n"
)


class RunCase(DeveloperCase):
    def setUp(self):
        super().setUp()
        self.mode = DeveloperMode(self.data, test_timeout=3)
        self.assertEqual(self.apply(self.review()).state, EffectState.CONFIRMED)
        self.session = self.mode.status()["sessions"][0]
        self.copy = Path(self.session["worktree"])

    def stub(self, code=0, body=None):
        # A repository file named pytest.py is what `python -m pytest` imports from the copy.
        (self.copy / "pytest.py").write_text(body or STUB.format(code=code), encoding="utf-8")

    def review_tests(self, **kwargs):
        return self.mode.prepare("prepare_tests", {"session_id": self.session["id"], **kwargs})

    def run_review(self, review):
        return self.mode(
            proposal("developer", "run_tests", {"request_id": review["request_id"], "payload_hash": review["payload_hash"]})
        )


class ReviewTests(RunCase):
    def test_review_says_it_executes_repository_code_and_runs_nothing(self):
        self.stub()
        review = self.review_tests()
        preview = review["preview"]
        self.assertEqual(preview["python"], sys.executable)
        self.assertIn("EXECUTA CÓDIGO DO REPOSITÓRIO", preview["effect"])
        self.assertIn("rede", preview["effect"])
        self.assertEqual(self.mode.status()["runs"], [])
        keys = {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}
        self.assertEqual(self.mode.action(keys), "run_tests")
        self.assertIn("executar o pytest", self.mode.summary(keys))

    def test_bad_interpreters_and_targets_are_refused(self):
        (self.copy / "tests").mkdir()
        (self.copy / "tests" / "test_a.py").write_text("x = 1\n", encoding="utf-8")
        planted = self.copy / "python"
        planted.write_text("#!/bin/sh\n", encoding="utf-8")
        link = self.copy / "alvo"
        try:
            link.symlink_to(self.copy / "tests", target_is_directory=True)
        except OSError:
            link = None
        for kwargs in (
            {"python": "python"},
            {"python": str(self.copy / "nao-existe")},
            {"python": str(planted)},
            {"python": str(Path(sys.executable).parent)},
            {"python": str(self.data / "outro.exe")},
            {"target": "-x"},
            {"target": "--pdb"},
            {"target": "../fora"},
            {"target": "/etc"},
            {"target": "tests; rm -rf /"},
            {"target": "tests/test_a.py::x"},
            {"target": "nao-existe"},
            {"target": ".git"},
            {"target": 5},
        ) + (({"target": "alvo"},) if link else ()):
            with self.assertRaises(ValueError, msg=str(kwargs)):
                self.review_tests(**kwargs)
        self.assertEqual(self.review_tests(target="tests/test_a.py")["preview"]["target"], "tests/test_a.py")
        self.mode.discard()
        self.assertEqual(self.review_tests(target="tests\\test_a.py")["preview"]["target"], "tests/test_a.py")
        self.mode.discard()
        with self.assertRaises(ValueError):
            self.review_tests(target="tests/")

    def test_session_must_exist_and_stay_on_its_branch(self):
        with self.assertRaises(DeveloperError):
            self.mode.prepare("prepare_tests", {"session_id": "0" * 12})
        sh("checkout", "-q", "-b", "outra", cwd=self.copy)
        with self.assertRaises(DeveloperError):
            self.review_tests()


class ExecutionTests(RunCase):
    def test_passing_run_is_confirmed_with_output_and_no_credentials(self):
        self.stub(0)
        os.environ["JARVIS_TEST_SECRET"] = "segredo"
        self.addCleanup(os.environ.pop, "JARVIS_TEST_SECRET", None)
        receipt = self.run_review(self.review_tests())
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertEqual(receipt.evidence["exit_code"], 0)
        run = self.mode.status()["runs"][0]
        self.assertIn("SECRET None", run["output"])
        self.assertIn("'-q'", run["output"])
        self.assertIn("no:cacheprovider", run["output"])
        self.assertIn(self.copy.name, run["output"])
        self.assertFalse(run["timed_out"])

    def test_failing_tests_are_a_confirmed_result_not_a_hidden_failure(self):
        self.stub(1)
        receipt = self.run_review(self.review_tests())
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        self.assertIn("falharam", receipt.message)
        self.assertEqual(self.mode.status()["runs"][0]["exit_code"], 1)

    def test_usage_error_is_failed_but_shows_output(self):
        self.stub(4)
        receipt = self.run_review(self.review_tests())
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertEqual(self.mode.status()["runs"][0]["exit_code"], 4)

    def test_target_is_passed_after_the_fixed_options(self):
        self.stub()
        (self.copy / "tests").mkdir()
        self.run_review(self.review_tests(target="tests"))
        self.assertIn("'tests']", self.mode.status()["runs"][0]["output"])

    def test_timeout_kills_the_process_tree_and_is_uncertain(self):
        child = self.root / "filho-vivo"
        # The path goes through repr(): Windows temp paths contain sequences such as \\U that would
        # otherwise be read as escapes and break the stub.
        self.stub(body=(
            "import subprocess, sys, time\n"
            f"child = {str(child)!r}\n"
            "code = 'import time, pathlib\\ntime.sleep(8)\\npathlib.Path(' + repr(child) + ').write_text(\"vivo\")'\n"
            "subprocess.Popen([sys.executable, '-c', code])\n"
            "time.sleep(60)\n"
        ))
        started = time.monotonic()
        receipt = self.run_review(self.review_tests())
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(receipt.state, EffectState.UNCERTAIN)
        self.assertTrue(self.mode.status()["runs"][0]["timed_out"])
        time.sleep(7)
        self.assertFalse(child.exists(), "the grandchild must be killed with the tree")

    def test_output_is_bounded(self):
        self.stub(body="import sys\nsys.stdout.write('x' * 2_000_000)\n")
        receipt = self.run_review(self.review_tests())
        self.assertEqual(receipt.state, EffectState.CONFIRMED)
        run = self.mode.status()["runs"][0]
        self.assertTrue(run["truncated"])
        self.assertLessEqual(len(run["output"]), 64 * 1024)

    def test_code_changed_after_review_is_not_executed(self):
        self.stub()
        review = self.review_tests()
        (self.copy / "pytest.py").write_text("print('trocado')\n", encoding="utf-8")
        receipt = self.run_review(review)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertTrue(receipt.evidence.get("execution_skipped"))
        self.assertEqual(self.mode.status()["runs"], [])

    def test_new_untracked_file_after_review_blocks_the_run(self):
        self.stub()
        review = self.review_tests()
        (self.copy / "conftest.py").write_text("print('injetado')\n", encoding="utf-8")
        self.assertEqual(self.run_review(review).state, EffectState.FAILED)

    def test_review_is_single_use_and_runs_are_limited_and_reset(self):
        self.stub()
        review = self.review_tests()
        self.assertEqual(self.run_review(review).state, EffectState.CONFIRMED)
        self.assertEqual(self.run_review(review).state, EffectState.FAILED)
        for _ in range(6):
            self.run_review(self.review_tests())
        self.assertEqual(len(self.mode.status()["runs"]), 5)
        self.mode.discard()
        self.assertEqual(len(self.mode.status()["runs"]), 5, "discarding a review keeps results")
        self.mode.reset()
        self.assertEqual(self.mode.status()["runs"], [])

    def test_action_and_kind_must_match(self):
        self.stub()
        review = self.review_tests()
        receipt = self.mode(proposal("developer", "apply_edit", {"request_id": review["request_id"], "payload_hash": review["payload_hash"]}))
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertEqual(self.mode.status()["runs"], [])
