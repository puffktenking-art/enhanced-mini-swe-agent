"""Evidence-backed task semantics and non-executing reproduction plans."""

from dataclasses import dataclass, field


@dataclass(kw_only=True)
class IssueEvidence:

    kind: str
    text: str
    start_line: int
    end_line: int


@dataclass(kw_only=True)
class CodeBlock:
    language: str = ""
    code: str
    start_line: int
    end_line: int


@dataclass(kw_only=True)
class IssueContext:

    raw_issue: str
    actual: str = "unknown"
    expected: str = "unknown"
    keywords: list[str] = field(default_factory=list)
    paths: list[str] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)
    constraints: list[str] = field(default_factory=list)
    evidence: list[IssueEvidence] = field(default_factory=list)
    unknowns: list[str] = field(default_factory=list)
    code_blocks: list[CodeBlock] = field(default_factory=list)
    reproduction_steps: list[str] = field(default_factory=list)
    inferences: dict[str, str] = field(default_factory=dict)
