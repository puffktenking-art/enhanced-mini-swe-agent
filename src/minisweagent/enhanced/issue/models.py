"""Evidence-backed task semantics and non-executing reproduction plans."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class IssueEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str
    text: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)


class CodeBlock(BaseModel):
    language: str = ""
    code: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)


class IssueContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    raw_issue: str
    actual: str = "unknown"
    expected: str = "unknown"
    keywords: list[str] = Field(default_factory=list)
    paths: list[str] = Field(default_factory=list)
    symbols: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    evidence: list[IssueEvidence] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)
    code_blocks: list[CodeBlock] = Field(default_factory=list)
    reproduction_steps: list[str] = Field(default_factory=list)
    inferences: dict[str, str] = Field(default_factory=dict)
    model_calls: int = 0
    model_cost: float | None = Field(default=0.0, ge=0)
    analysis_error: str | None = None


class ReproductionPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo_hint: str = ""
    steps: list[str] = Field(default_factory=list)
    scripts: list[CodeBlock] = Field(default_factory=list)
    commands: list[str] = Field(default_factory=list)
    assertions: list[str] = Field(default_factory=list)
    evidence: list[IssueEvidence] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)
    execution_policy: Literal["isolated_environment_only"] = "isolated_environment_only"
    status: Literal["not_run"] = "not_run"
    baseline_result: Literal["unknown"] = "unknown"
