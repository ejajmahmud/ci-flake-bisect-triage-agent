"""Core CI log parser, Shannon entropy + flip-rate flake detector, and bisect culprit ranker."""
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple


LOG_LINE_RE = re.compile(
    r"^(?:(?P<test>[A-Za-z0-9_.:/-]+)\s+\.\.\.\s+(?P<status>ok|PASS|FAIL|ERROR|SKIP)|"
    r"(?P<status2>PASSED|FAILED|ERROR|SKIPPED)\s+(?P<test2>[A-Za-z0-9_.:/-]+))",
    re.IGNORECASE,
)


class CiTriageError(Exception):
    """Raised when CI logs or history matrices are invalid."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class CommitRecord:
    """Ordered commit metadata along a CI branch."""

    sha: str
    changed_files: Tuple[str, ...] = ()
    author: str = ""

    def __init__(self, sha: str, changed_files: Iterable[str] = (), author: str = "") -> None:
        if not sha or not sha.strip():
            raise CiTriageError("EMPTY_COMMIT_SHA", "Commit sha cannot be empty.")
        object.__setattr__(self, "sha", sha.strip())
        object.__setattr__(self, "changed_files", tuple(str(f).strip() for f in changed_files if str(f).strip()))
        object.__setattr__(self, "author", author.strip())


@dataclass(frozen=True)
class TestRunRecord:
    """Single test observation on a specific commit."""

    test_name: str
    commit_sha: str
    passed: bool
    error_signature: str = ""
    target_file: str = ""


@dataclass(frozen=True)
class TestTriageResult:
    """Per-test flakiness and regression analysis."""

    test_name: str
    total_runs: int
    pass_rate: float
    entropy: float
    flip_rate: float
    classification: str  # HEALTHY | FLAKY | REGRESSION | ALWAYS_FAILING
    culprit_commit: Optional[str]
    confidence: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "test_name": self.test_name,
            "total_runs": self.total_runs,
            "pass_rate": round(self.pass_rate, 4),
            "entropy": round(self.entropy, 4),
            "flip_rate": round(self.flip_rate, 4),
            "classification": self.classification,
            "culprit_commit": self.culprit_commit,
            "confidence": round(self.confidence, 4),
        }


@dataclass(frozen=True)
class CulpritCandidate:
    """Ranked culprit commit responsible for deterministic regressions."""

    commit_sha: str
    score: float
    regressed_tests: Tuple[str, ...]
    file_overlap_hits: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "commit_sha": self.commit_sha,
            "score": round(self.score, 4),
            "regressed_tests": list(self.regressed_tests),
            "file_overlap_hits": self.file_overlap_hits,
        }


@dataclass(frozen=True)
class CiTriageReport:
    """Aggregated flake/regression triage output."""

    tests: Tuple[TestTriageResult, ...]
    flaky_tests: Tuple[str, ...]
    regressed_tests: Tuple[str, ...]
    ranked_culprits: Tuple[CulpritCandidate, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tests": [t.to_dict() for t in self.tests],
            "flaky_tests": list(self.flaky_tests),
            "regressed_tests": list(self.regressed_tests),
            "ranked_culprits": [c.to_dict() for c in self.ranked_culprits],
        }


def binary_entropy(p: float) -> float:
    """Compute binary Shannon entropy H(p) in [0.0, 1.0]."""
    if p <= 0.0 or p >= 1.0:
        return 0.0
    return -(p * math.log2(p) + (1.0 - p) * math.log2(1.0 - p))


def parse_ci_log(log_text: str, commit_sha: str) -> List[TestRunRecord]:
    """Parse unittest/pytest-style CI build logs into TestRunRecord entries."""
    if not commit_sha or not commit_sha.strip():
        raise CiTriageError("EMPTY_COMMIT_SHA", "commit_sha is required when parsing CI logs.")
    records: List[TestRunRecord] = []
    for raw in (log_text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        m = LOG_LINE_RE.match(line)
        if not m:
            continue
        test_name = m.group("test") or m.group("test2") or ""
        status = (m.group("status") or m.group("status2") or "").upper()
        if status in ("SKIP", "SKIPPED"):
            continue
        passed = status in ("OK", "PASS", "PASSED")
        records.append(TestRunRecord(test_name=test_name, commit_sha=commit_sha.strip(), passed=passed))
    return records


def _detect_step_regression(outcomes: List[Tuple[str, bool]]) -> Optional[Tuple[int, float]]:
    """Find best pass->fail changepoint index if outcomes follow a step regression."""
    n = len(outcomes)
    if n < 2:
        return None
    best_idx: Optional[int] = None
    best_purity = -1.0
    for split in range(1, n):
        before = [1 if o[1] else 0 for o in outcomes[:split]]
        after = [0 if o[1] else 1 for o in outcomes[split:]]
        # Must start passing and end failing
        if sum(before) == 0 or sum(after) == 0:
            continue
        purity = (sum(before) + sum(after)) / float(n)
        if purity > best_purity:
            best_purity = purity
            best_idx = split
    if best_idx is None:
        return None
    return best_idx, best_purity


def triage_ci_history(
    commits: List[CommitRecord],
    runs: Iterable[TestRunRecord],
    flake_flip_threshold: float = 0.25,
) -> CiTriageReport:
    """Separate flaky tests from deterministic commit regressions and rank culprit commits."""
    if not commits:
        raise CiTriageError("NO_COMMITS", "At least one CommitRecord is required.")
    commit_order = {c.sha: idx for idx, c in enumerate(commits)}
    commit_files = {c.sha: set(c.changed_files) for c in commits}

    grouped: Dict[str, List[TestRunRecord]] = defaultdict(list)
    for r in runs:
        if r.commit_sha in commit_order:
            grouped[r.test_name].append(r)

    if not grouped:
        raise CiTriageError("NO_MATCHING_RUNS", "No TestRunRecord entries matched provided commit SHAs.")

    test_results: List[TestTriageResult] = []
    flaky_tests: List[str] = []
    regressed_tests: List[str] = []
    culprit_tests: Dict[str, List[str]] = defaultdict(list)
    culprit_overlap: Dict[str, int] = defaultdict(int)
    culprit_scores: Dict[str, float] = defaultdict(float)

    for test_name in sorted(grouped.keys()):
        ordered = sorted(grouped[test_name], key=lambda rec: commit_order[rec.commit_sha])
        outcomes = [(rec.commit_sha, rec.passed) for rec in ordered]
        total = len(outcomes)
        passes = sum(1 for _, ok in outcomes if ok)
        pass_rate = passes / float(total)
        entropy = binary_entropy(pass_rate)

        transitions = sum(1 for i in range(1, total) if outcomes[i][1] != outcomes[i - 1][1])
        flip_rate = transitions / float(max(1, total - 1))

        classification = "HEALTHY"
        culprit_sha: Optional[str] = None
        confidence = 1.0

        if passes == total:
            classification = "HEALTHY"
        elif passes == 0:
            classification = "ALWAYS_FAILING"
            culprit_sha = outcomes[0][0]
            confidence = 0.7
        else:
            step = _detect_step_regression(outcomes)
            # A true step regression has exactly 1 transition (P->F) and high changepoint purity
            if step is not None and transitions == 1 and outcomes[0][1] and not outcomes[-1][1]:
                split_idx, purity = step
                classification = "REGRESSION"
                culprit_sha = outcomes[split_idx][0]
                confidence = purity
                regressed_tests.append(test_name)
                culprit_tests[culprit_sha].append(test_name)
                # File touch overlap boost
                target_files = {r.target_file for r in ordered if r.target_file}
                c_files = commit_files.get(culprit_sha, set())
                overlap = 0
                for tf in target_files:
                    if tf in c_files or any(cf.endswith(tf) or tf.endswith(cf) for cf in c_files):
                        overlap += 1
                if not target_files and c_files:
                    # Infer module stem match from test name (e.g. test_auth -> auth.py)
                    stem = test_name.split("::")[0].replace("test_", "").split(".")[0]
                    if stem and any(stem in cf for cf in c_files):
                        overlap += 1
                culprit_overlap[culprit_sha] += overlap
                culprit_scores[culprit_sha] += 1.0 + (0.5 * overlap)
            elif flip_rate >= flake_flip_threshold or entropy >= 0.5:
                classification = "FLAKY"
                confidence = min(1.0, (entropy + flip_rate) / 1.5)
                flaky_tests.append(test_name)
            else:
                classification = "FLAKY"
                confidence = 0.6
                flaky_tests.append(test_name)

        test_results.append(
            TestTriageResult(
                test_name=test_name,
                total_runs=total,
                pass_rate=pass_rate,
                entropy=entropy,
                flip_rate=flip_rate,
                classification=classification,
                culprit_commit=culprit_sha,
                confidence=confidence,
            )
        )

    ranked = sorted(
        (
            CulpritCandidate(
                commit_sha=sha,
                score=culprit_scores[sha],
                regressed_tests=tuple(sorted(culprit_tests[sha])),
                file_overlap_hits=culprit_overlap[sha],
            )
            for sha in culprit_tests
        ),
        key=lambda c: (-c.score, -len(c.regressed_tests), commit_order[c.commit_sha]),
    )

    return CiTriageReport(
        tests=tuple(test_results),
        flaky_tests=tuple(sorted(flaky_tests)),
        regressed_tests=tuple(sorted(regressed_tests)),
        ranked_culprits=tuple(ranked),
    )
