"""Unit tests for ci_flake_bisect_triage_agent."""
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout

from ci_flake_bisect_triage_agent import (
    CiTriageError,
    CommitRecord,
    TestRunRecord,
    binary_entropy,
    parse_ci_log,
    triage_ci_history,
)
from ci_flake_bisect_triage_agent.cli import main


class TestCiFlakeBisectTriageAgent(unittest.TestCase):
    def test_separates_flake_from_deterministic_regression(self) -> None:
        commits = [
            CommitRecord("c1", ["docs.md"]),
            CommitRecord("c2", ["billing.py"]),
            CommitRecord("c3", ["css.css"]),
            CommitRecord("c4", ["log.py"]),
        ]
        runs = [
            TestRunRecord("test_billing_tax", "c1", True, target_file="billing.py"),
            TestRunRecord("test_billing_tax", "c2", False, target_file="billing.py"),
            TestRunRecord("test_billing_tax", "c3", False, target_file="billing.py"),
            TestRunRecord("test_billing_tax", "c4", False, target_file="billing.py"),
            TestRunRecord("test_async_race", "c1", True),
            TestRunRecord("test_async_race", "c2", False),
            TestRunRecord("test_async_race", "c3", True),
            TestRunRecord("test_async_race", "c4", False),
        ]
        rep = triage_ci_history(commits, runs)
        self.assertEqual(rep.flaky_tests, ("test_async_race",))
        self.assertEqual(rep.regressed_tests, ("test_billing_tax",))
        self.assertEqual(rep.ranked_culprits[0].commit_sha, "c2")
        self.assertEqual(rep.ranked_culprits[0].file_overlap_hits, 1)

    def test_log_parser_and_entropy(self) -> None:
        self.assertAlmostEqual(binary_entropy(0.5), 1.0)
        self.assertEqual(binary_entropy(1.0), 0.0)
        log = """
        test_alpha ... ok
        test_beta ... FAIL
        PASSED tests/test_gamma.py::test_ok
        FAILED tests/test_delta.py::test_bad
        SKIPPED tests/test_skip.py::test_ignored
        """
        recs = parse_ci_log(log, "sha123")
        self.assertEqual(len(recs), 4)
        self.assertTrue(recs[0].passed)
        self.assertFalse(recs[1].passed)

    def test_errors_on_empty_inputs(self) -> None:
        with self.assertRaises(CiTriageError):
            triage_ci_history([], [])
        with self.assertRaises(CiTriageError):
            triage_ci_history([CommitRecord("c1")], [])
        with self.assertRaises(CiTriageError):
            parse_ci_log("ok", "")

    def test_cli_demo_and_missing_file(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["--demo"])
        self.assertEqual(code, 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["report"]["ranked_culprits"][0]["commit_sha"], "d4e5f6")

        err = io.StringIO()
        with redirect_stderr(err):
            fail_code = main(["--input-file", "missing_ci_data.json"])
        self.assertEqual(fail_code, 1)


if __name__ == "__main__":
    unittest.main()
