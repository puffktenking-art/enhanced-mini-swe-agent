"""Wire objects for the patch service. All fields round-trip through JSON."""

import hashlib
from dataclasses import dataclass, field


@dataclass
class IssueContext:
    raw_issue: str
    actual: str = ""
    expected: str = ""
    keywords: list[str] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)
    constraints: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    unknowns: list[str] = field(default_factory=list)


@dataclass
class Snippet:
    path: str
    symbol: str
    start_line: int
    end_line: int
    text: str
    score: float = 0.0


@dataclass
class RepoContext:
    revision: str
    snippets: list[Snippet]
    graph_ref: str = ""
    query_spec: dict = field(default_factory=dict)
    # B may materialize a small slice of its graph, keyed by qualified symbol.
    neighbors: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict):
        """Accept C's wire format or the ranked hits exported by B's retriever."""
        if "snippets" in data:
            return cls(**(data | {"snippets": [Snippet(**s) for s in data["snippets"]]}))
        return cls(
            revision=data["revision"],
            snippets=[
                Snippet(hit["path"], hit["symbol"], hit["start_line"], hit["end_line"], hit["snippet"], hit["score"])
                for hit in data["hits"]
            ],
            graph_ref=data.get("graph_ref", ""),
            query_spec=data.get("query_spec", {}),
            neighbors=data.get("neighbors", {}),
        )


@dataclass
class TestResult:
    __test__ = False
    revision: str
    statuses: dict[str, str] = field(default_factory=dict)
    before_status: dict[str, str] = field(default_factory=dict)
    stdout: str = ""
    elapsed: float = 0.0
    errors: list[str] = field(default_factory=list)
    returncode: int | None = None
    exception_info: str = ""
    stage: str = "targeted"

    @classmethod
    def from_execution(cls, revision: str, output: dict, **fields):
        return cls(revision, stdout=output.get("output", ""), returncode=output.get("returncode"),
                   exception_info=output.get("exception_info", ""), **fields)

    def raw_log(self) -> str:
        return "\n".join(x for x in [self.stdout, *self.errors, self.exception_info] if x)


@dataclass
class PatchPlan:
    target_symbols: list[str]
    steps: list[str]
    expected_effect: str
    risk: str


@dataclass
class PatchCandidate:
    candidate_id: str
    base_revision: str
    diff: str
    changed_symbols: list[str]
    plan: PatchPlan | None
    risk: str
    reason: str

    @classmethod
    def from_dict(cls, data: dict):
        return cls(**(data | {"plan": PatchPlan(**data["plan"]) if data.get("plan") else None}))

    @classmethod
    def create(cls, revision: str, diff: str, *, reason: str, symbols=(), plan: PatchPlan | None = None):
        digest = hashlib.sha256((revision + "\0" + diff).encode()).hexdigest()
        return cls(digest, revision, diff, list(symbols), plan, plan.risk if plan else "unknown", reason)


@dataclass
class SnapshotRef:
    snapshot_id: str
    revision: str
    candidate_id: str | None
    diff_hash: str
    restore_status: str
    changes: dict[str, str]  # base-relative path -> A, M, D or T


@dataclass
class RestoreResult:
    snapshot: SnapshotRef
    previous_revision: str
    verified: bool


@dataclass(frozen=True)
class Location:
    path: str
    line: int
    symbol: str = ""


@dataclass
class Diagnosis:
    category: str
    failed_tests: list[str]
    locations: list[Location]
    evidence: list[str]
    hypothesis: str
    suggestion: str
    unknowns: list[str]
    error_type: str
    regression_status: str
    regressed_tests: list[str]
    assertions: list[str]
    revision: str
    query_spec: dict
    raw_log_ref: str

    @classmethod
    def from_dict(cls, data: dict):
        return cls(**(data | {"locations": [Location(**loc) for loc in data["locations"]]}))
