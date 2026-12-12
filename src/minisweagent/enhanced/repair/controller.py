"""Pure repair policy. The orchestrator executes decisions and reports events back."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Action(str, Enum):
    SEARCH = "search"
    PATCH = "patch"
    TEST = "test"
    DIAGNOSE = "diagnose"
    ROLLBACK = "rollback"
    FINALIZE = "finalize"
    STOP = "stop"


class Event(str, Enum):
    START = "start"
    SEARCH_READY = "search_ready"
    SEARCH_EMPTY = "search_empty"
    PATCH_READY = "patch_ready"
    PATCH_FAILED = "patch_failed"
    TEST_PASSED = "test_passed"
    TEST_FAILED = "test_failed"
    REGRESSION = "regression"
    DIAGNOSIS_NEW_LOCATION = "diagnosis_new_location"
    DIAGNOSIS_REVISE = "diagnosis_revise"
    ROLLBACK_DONE = "rollback_done"
    ENVIRONMENT_ERROR = "environment_error"


@dataclass(frozen=True)
class Budget:
    model_calls_left: int
    test_runs_left: int
    repair_attempts_left: int
    tokens_left: int = 1000000
    cost_usd_left: float = float("inf")

    def __post_init__(self) -> None:
        if (
            min(
                self.model_calls_left,
                self.test_runs_left,
                self.repair_attempts_left,
                self.tokens_left,
                self.cost_usd_left,
            )
            < 0
        ):
            raise ValueError("budget counters must be non-negative")


@dataclass(frozen=True)
class RepairDecision:
    action: Action
    reason: str
    remaining_budget: Budget
    query_spec: str = ""
    target_snapshot: str | None = None


@dataclass
class RepairController:
    budget: Budget
    action: Action | None = None
    repeated_failures: int = 0
    max_repeated_failures: int = 2
    stop_on_consecutive_failures: bool = True
    empty_searches: int = 0
    max_empty_searches: int = 2
    history: list[tuple[Event, RepairDecision]] = field(default_factory=list)
    seen_candidates: set[str] = field(default_factory=set)
    failure_counts: dict[str, int] = field(default_factory=dict)

    def decide(
        self,
        event: Event,
        *,
        query: str = "",
        target_snapshot: str | None = None,
        candidate_hash: str | None = None,
        failure_fingerprint: str | None = None,
    ) -> RepairDecision:
        next_action, reason = self._transition(event)
        if event == Event.REGRESSION and not target_snapshot:
            raise ValueError("rollback requires a target snapshot")
        if candidate_hash and event == Event.PATCH_READY:
            if candidate_hash in self.seen_candidates:
                next_action, reason = Action.STOP, "candidate patch was already tried"
            self.seen_candidates.add(candidate_hash)
        if failure_fingerprint and event in {Event.TEST_FAILED, Event.PATCH_FAILED}:
            count = self.failure_counts.get(failure_fingerprint, 0) + 1
            self.failure_counts[failure_fingerprint] = count
            if count >= self.max_repeated_failures:
                next_action, reason = Action.STOP, "same failure repeated"
        if event == Event.SEARCH_EMPTY:
            self.empty_searches += 1
        elif event == Event.SEARCH_READY:
            self.empty_searches = 0
        if event in {Event.TEST_FAILED, Event.PATCH_FAILED}:
            self.repeated_failures += 1
        elif event in {Event.TEST_PASSED, Event.SEARCH_READY}:
            self.repeated_failures = 0
        if next_action in {Action.PATCH, Action.DIAGNOSE} and (
            self.budget.model_calls_left == 0
            or self.budget.tokens_left == 0
            or self.budget.cost_usd_left == 0
            or (next_action == Action.PATCH and self.budget.repair_attempts_left == 0)
        ):
            next_action, reason = Action.STOP, "model or repair budget exhausted"
        if next_action == Action.TEST and self.budget.test_runs_left == 0:
            next_action, reason = Action.STOP, "test budget exhausted"
        if self.stop_on_consecutive_failures and self.repeated_failures >= self.max_repeated_failures and next_action in {Action.PATCH, Action.SEARCH}:
            next_action, reason = Action.STOP, "repeated failures reached the limit"
        if self.empty_searches >= self.max_empty_searches and next_action == Action.SEARCH:
            next_action, reason = Action.STOP, "search retries reached the limit"
        decision = RepairDecision(next_action, reason, self.budget, query, target_snapshot)
        self.action = next_action
        self.history.append((event, decision))
        return decision

    def record_usage(
        self,
        *,
        model_calls: int = 0,
        test_runs: int = 0,
        repair_attempts: int = 0,
        tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> None:
        if min(model_calls, test_runs, repair_attempts, tokens, cost_usd) < 0:
            raise ValueError("usage increments must be non-negative")
        self.budget = Budget(
            self.budget.model_calls_left - model_calls,
            self.budget.test_runs_left - test_runs,
            self.budget.repair_attempts_left - repair_attempts,
            self.budget.tokens_left - tokens,
            self.budget.cost_usd_left - cost_usd,
        )

    def _transition(self, event: Event) -> tuple[Action, str]:
        transitions: dict[Event, tuple[set[Action | None], Action, str]] = {
            Event.START: ({None}, Action.SEARCH, "start repository search"),
            Event.SEARCH_READY: ({Action.SEARCH}, Action.PATCH, "relevant code found"),
            Event.SEARCH_EMPTY: ({Action.SEARCH}, Action.SEARCH, "refine search query"),
            Event.PATCH_READY: ({Action.PATCH}, Action.TEST, "test generated patch"),
            Event.PATCH_FAILED: ({Action.PATCH}, Action.DIAGNOSE, "diagnose patch failure"),
            Event.TEST_PASSED: ({Action.TEST}, Action.FINALIZE, "visible tests passed"),
            Event.TEST_FAILED: ({Action.TEST}, Action.DIAGNOSE, "diagnose failing tests"),
            Event.REGRESSION: ({Action.TEST, Action.DIAGNOSE}, Action.ROLLBACK, "rollback regression"),
            Event.DIAGNOSIS_NEW_LOCATION: ({Action.DIAGNOSE}, Action.SEARCH, "search using failure evidence"),
            Event.DIAGNOSIS_REVISE: ({Action.DIAGNOSE}, Action.PATCH, "revise existing patch"),
            Event.ROLLBACK_DONE: ({Action.ROLLBACK}, Action.TEST, "verify restored snapshot"),
            Event.ENVIRONMENT_ERROR: ({None, *Action}, Action.STOP, "execution environment failed"),
        }
        allowed, action, reason = transitions[event]
        if self.action not in allowed:
            raise ValueError(f"event {event.value} is invalid after {self.action}")
        return action, reason
