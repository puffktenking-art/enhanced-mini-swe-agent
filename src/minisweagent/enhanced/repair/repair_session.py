"""B-side handoff between repository search and repair decisions."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from ..repository.context_pack import ContextPage, context_page
from ..repository.feedback import SearchFeedback, from_test_failure
from ..repository.retrieval import Embedder, RepoContext, RepositoryIndex, RetrievalVariant, retrieve_variant
from .controller import Action, Budget, Event, RepairController, RepairDecision


@dataclass(frozen=True)
class SearchResult:
    context: RepoContext
    first_page: ContextPage
    decision: RepairDecision


@dataclass
class RepairSession:
    root: Path
    revision: str
    issue: str
    controller: RepairController
    index: RepositoryIndex
    feedback: SearchFeedback | None = None
    last_test_name: str = ""
    last_test_output: str = ""
    context: RepoContext | None = None
    searches: list[RepoContext] = field(default_factory=list)

    @classmethod
    def create(cls, root: Path, revision: str, issue: str, budget: Budget) -> RepairSession:
        return cls(root.resolve(), revision, issue, RepairController(budget), RepositoryIndex.create(root, revision))

    def start(self) -> RepairDecision:
        return self.controller.decide(Event.START)

    def search(
        self, *, variant: RetrievalVariant = "issue_graph", embed: Embedder | None = None, top_k: int = 8
    ) -> SearchResult:
        if self.controller.action != Action.SEARCH:
            raise ValueError("search is only allowed after a SEARCH decision")
        context = retrieve_variant(
            self.root,
            self.revision,
            self.issue,
            variant=variant,
            top_k=top_k,
            feedback=self.feedback,
            embed=embed,
            index=self.index,
        )
        self.context = context
        self.searches.append(context)
        decision = self.controller.decide(Event.SEARCH_READY if context.hits else Event.SEARCH_EMPTY)
        return SearchResult(context, context_page(context), decision)

    def patch_ready(self, diff: str, *, model_calls: int = 1, tokens: int = 0, cost_usd: float = 0.0,
                    deduplicate_candidate: bool = True) -> RepairDecision:
        if self.controller.action != Action.PATCH:
            raise ValueError("patch is only allowed after a PATCH decision")
        self.controller.record_usage(model_calls=model_calls, repair_attempts=1, tokens=tokens, cost_usd=cost_usd)
        candidate = hashlib.sha256(diff.encode()).hexdigest() if deduplicate_candidate else None
        return self.controller.decide(Event.PATCH_READY, candidate_hash=candidate)

    def test_result(self, passed: bool, test_name: str, output: str, *, failure_scope: str = "",
                    count_failure: bool = True) -> RepairDecision:
        if self.controller.action != Action.TEST:
            raise ValueError("test result is only allowed after a TEST decision")
        self.controller.record_usage(test_runs=1)
        self.last_test_name, self.last_test_output = test_name, output
        if passed:
            return self.controller.decide(Event.TEST_PASSED)
        failure_text = output[-2000:]
        if failure_scope:
            failure_text = re.sub(r"\b(?:in )?\d+(?:\.\d+)?s\b", "<duration>", failure_text)
            failure_text = re.sub(r"0x[0-9a-fA-F]+", "<address>", failure_text)
        fingerprint = hashlib.sha256(re.sub(r"\s+", " ", f"{test_name} {failure_text}").encode()).hexdigest()
        if failure_scope:
            fingerprint = hashlib.sha256(f"{failure_scope}:{fingerprint}".encode()).hexdigest()
        return self.controller.decide(Event.TEST_FAILED, failure_fingerprint=fingerprint if count_failure else None)

    def diagnosis(
        self, *, new_location: bool, evidence: str = "", model_calls: int = 1, tokens: int = 0, cost_usd: float = 0.0
    ) -> RepairDecision:
        if self.controller.action != Action.DIAGNOSE:
            raise ValueError("diagnosis is only allowed after a DIAGNOSE decision")
        self.controller.record_usage(model_calls=model_calls, tokens=tokens, cost_usd=cost_usd)
        if new_location:
            self.feedback = from_test_failure(
                self.issue, self.last_test_name, f"{self.last_test_output}\n{evidence[:1000]}"
            )
            return self.controller.decide(Event.DIAGNOSIS_NEW_LOCATION, query=self.feedback.query)
        return self.controller.decide(Event.DIAGNOSIS_REVISE)

    def patch_failed(self, output: str) -> RepairDecision:
        if self.controller.action != Action.PATCH:
            raise ValueError("patch failure is only allowed after a PATCH decision")
        fingerprint = hashlib.sha256(re.sub(r"\s+", " ", output[-2000:]).encode()).hexdigest()
        return self.controller.decide(Event.PATCH_FAILED, failure_fingerprint=fingerprint)

    def regression(self, target_snapshot: str) -> RepairDecision:
        return self.controller.decide(Event.REGRESSION, target_snapshot=target_snapshot)

    def rollback_done(self) -> RepairDecision:
        return self.controller.decide(Event.ROLLBACK_DONE)

    def environment_error(self) -> RepairDecision:
        return self.controller.decide(Event.ENVIRONMENT_ERROR)

    def refresh(self, revision: str, changed_paths: set[str]) -> None:
        self.index.refresh(revision, changed_paths)
        self.revision = revision
