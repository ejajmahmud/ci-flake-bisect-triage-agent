"""CLI entrypoint for ci-flake-bisect-triage-agent."""
import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .core import CiTriageError, CommitRecord, TestRunRecord, triage_ci_history


DEMO_DATA: Dict[str, Any] = {
    "commits": [
        {"sha": "a1b2c3", "changed_files": ["README.md"]},
        {"sha": "d4e5f6", "changed_files": ["src/auth.py", "tests/test_auth.py"]},
        {"sha": "789abc", "changed_files": ["src/styles.css"]},
        {"sha": "def012", "changed_files": ["src/metrics.py"]},
    ],
    "runs": [
        {"test_name": "test_auth_token", "commit_sha": "a1b2c3", "passed": True},
        {"test_name": "test_auth_token", "commit_sha": "d4e5f6", "passed": False},
        {"test_name": "test_auth_token", "commit_sha": "789abc", "passed": False},
        {"test_name": "test_auth_token", "commit_sha": "def012", "passed": False},
        {"test_name": "test_network_retry", "commit_sha": "a1b2c3", "passed": True},
        {"test_name": "test_network_retry", "commit_sha": "d4e5f6", "passed": False},
        {"test_name": "test_network_retry", "commit_sha": "789abc", "passed": True},
        {"test_name": "test_network_retry", "commit_sha": "def012", "passed": False},
        {"test_name": "test_math_core", "commit_sha": "a1b2c3", "passed": True},
        {"test_name": "test_math_core", "commit_sha": "d4e5f6", "passed": True},
        {"test_name": "test_math_core", "commit_sha": "789abc", "passed": True},
        {"test_name": "test_math_core", "commit_sha": "def012", "passed": True},
    ],
}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ci-flake-bisect-triage-agent",
        description="Separate flaky CI tests from deterministic regressions and rank culprit commits.",
    )
    parser.add_argument("--input-file", default=None, help="JSON file containing commits and runs")
    parser.add_argument("--demo", action="store_true", help="Run built-in CI flake & bisect triage demo")
    args = parser.parse_args(argv)

    try:
        payload = json.loads(Path(args.input_file).read_text(encoding="utf-8")) if args.input_file else DEMO_DATA
        commits = [CommitRecord(c["sha"], c.get("changed_files", [])) for c in payload.get("commits", [])]
        runs = [
            TestRunRecord(
                test_name=r["test_name"],
                commit_sha=r["commit_sha"],
                passed=bool(r["passed"]),
                target_file=r.get("target_file", ""),
            )
            for r in payload.get("runs", [])
        ]
        report = triage_ci_history(commits, runs)
        print(json.dumps({"status": "ok", "report": report.to_dict()}, indent=2))
        return 0
    except (CiTriageError, KeyError, TypeError, ValueError, OSError) as exc:
        code = getattr(exc, "code", "CLI_INPUT_ERROR")
        print(json.dumps({"status": "error", "code": code, "message": str(exc)}, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
