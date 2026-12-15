"""CI Flake & Bisect Triage Agent: entropy flake scoring, changepoint bisect, and culprit ranking."""
from .core import (
    CiTriageError,
    CiTriageReport,
    CommitRecord,
    CulpritCandidate,
    TestRunRecord,
    TestTriageResult,
    binary_entropy,
    parse_ci_log,
    triage_ci_history,
)

__version__ = "0.1.0"
__all__ = [
    "CiTriageError",
    "CiTriageReport",
    "CommitRecord",
    "CulpritCandidate",
    "TestRunRecord",
    "TestTriageResult",
    "binary_entropy",
    "parse_ci_log",
    "triage_ci_history",
]
