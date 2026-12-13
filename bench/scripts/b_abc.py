"""A's public issue facts and visible test ranking on the exact B+C snapshot."""

import re

from b_alignment import evidence_hint, projected
from b_bc import GuardC, PreviewC
from b_paired import clean_check
from b_replay import outcome
from experiments.v7.gate import accept, clean_controls, failures
from minisweagent.enhanced.issue import analyze, plan_reproduction
from minisweagent.enhanced.patch.visible_check import check_id, probe_kind
from minisweagent.enhanced.testing import compare, select

from minisweagent.enhanced.repair.review import Status, digest
from minisweagent.enhanced.repository.v4.catalog import Catalog, public_node
from minisweagent.enhanced.repository.v4.contrast import contrast_note, iterator_note


def select_control(issue, tests: Catalog, diff: str, *, align: bool = False) -> dict | None:
    if align:
        candidate = projected(issue.model_dump(), tests.graph, diff, tests.candidates)
    else:
        plan = select(issue, tests.graph, diff, {}, {"candidates": tests.candidates, "max_tests": 1, "max_seconds": 30})
        candidate = next(iter(plan["tests"]), None)
    if not candidate or candidate["score"] <= 0 or candidate["tier"] == "regression":
        return None
    node = candidate["id"]
    path, *parts = node.split("::")
    if (
        not node
        or node != public_node(path, ".".join(parts))
        or not any(c["id"] == node and c["path"] == path and c["symbol"] == parts[-1] for c in tests.candidates)
    ):
        raise ValueError("Expected a public node from the original catalog")
    return candidate


def passed_count(out: dict) -> int:
    result = outcome(out)
    if result["status"] != Status.PASS or re.search(r"\b[1-9]\d* (skipped|xfailed|xpassed|errors?)\b", out["output"]):
        return 0
    return result["passed"]


def statuses(base: dict, draft: dict) -> dict:
    def rows(observed: dict) -> dict:
        return {"tests": {key: {"status": value} for key, value in observed.items()}}

    result = compare(rows(base), rows(draft))
    return {
        "counts": result["counts"],
        "all_pass": result["all_observed_pass"],
        "clean_controls": clean_controls(base),
        "failures": failures(base, draft),
    }


class CheckedABC(GuardC):
    """Add one relevant public control only when no original repository control is preserved."""

    align = False
    cue_shown = False
    contrast_shown = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.hints.tests is None or self.hints.tests.revision != self.versions.base_revision:
            raise ValueError("Missing original test index")
        self.issue = analyze(self.paired_task["problem_statement"], budget=0)
        self.plan = plan_reproduction(self.issue)
        self.a_command = ""
        self.a_count = 0
        self.a_test: dict = {}
        self.a_reviews: list[dict] = []
        self.events.record("a_issue", digest=digest(self.issue.raw_issue), candidates=len(self.hints.tests.candidates))

    def _observations(self) -> tuple[dict, dict]:
        base, current = {}, {}
        for command, _ in self.checks.values():
            key = check_id(command)
            name = key if probe_kind(command) == "repository" else f"public:{key}"
            for index, row in ((0, base), (self.index, current)):
                if (index, key) in self.outcomes:
                    row[name] = self.outcomes[index, key].lower()
        return base, current

    def _diagnosis(self, out: dict, diff: str, command: str = "", phase: str = "native", **kwargs) -> str:
        if command and command == self.a_command:
            failed = outcome(out)["status"] == Status.FAIL and not re.search(r"(?m)^ERROR ", out["output"])
            if not failed and passed_count(out) != self.a_count:
                out = out | {"returncode": None, "exception_info": "Missing or changed public test count"}
        return super()._diagnosis(out, diff, command, phase, **kwargs)

    def _ensure_control(self, diff: str) -> str:
        if not self._active() or diff != self.saved[self.index][0]:
            return "no_active_patch"
        base, current = self._observations()
        if clean_controls(base) and all(current.get(k) == "passed" for k in base if not k.startswith("public:")):
            return "existing"
        if self.a_test or not self._room():
            return "bounded"
        item = select_control(self.issue, self.hints.tests, diff, align=self.align)
        if not item:
            return "no_match"
        command = "python -m pytest -q -ra --tb=short --color=no -- " + item["id"]
        key = check_id(command)
        if any(check_id(cmd) == key for cmd, _ in self.checks.values()):
            return "duplicate"
        self.a_test = {"node": item["id"], "check": key, "score": item["score"], "patch": digest(diff)}
        raw = clean_check(self.paired_task, self.paired_pin, "", command)
        self.a_count = passed_count(raw)
        if not self.a_count:
            return "base_unavailable"
        self.a_command = command
        self._diagnosis(raw, "", command, phase="a_control", snapshot=0)
        if self.outcomes[0, key] != "PASSED":
            return "base_unavailable"
        self.checks["a_control"] = (command, "a_selected")
        self.events.record("a_control", snapshot=self.index, node=item["id"], check=key, count=self.a_count)
        # PairedMixin replays missing controls on the exact export and confirms any regression before acting.
        return "selected"

    def _review(self, submission: dict, can_retry: bool) -> str:
        reason = self._ensure_control(submission["extra"]["submission"])
        note = super()._review(submission, can_retry)
        base, current = self._observations()
        diff = submission["extra"]["submission"]
        previous = self.a_reviews[-1] if self.a_reviews else None
        stable = bool(previous and previous["base"] == base and previous["current"].keys() == current.keys())
        decision = statuses(base, current) | {
            "base": base,
            "current": current,
            "reason": reason,
            "candidate": digest(diff),
            "snapshot": self.index,
            "retry": bool(note),
            "corrected": bool(diff and stable and accept(base, previous["current"], current)),
        }
        self.a_reviews.append(decision)
        self.events.record("a_review", **decision)
        return note

    def a_summary(self, diff: str) -> dict:
        if diff and (not self.a_reviews or self.a_reviews[-1]["candidate"] != digest(diff)):
            raise ValueError("A review was not performed on this export")
        return {
            "issue_sha256": digest(self.issue.raw_issue),
            "aligned": self.align,
            "cue_shown": self.cue_shown,
            "contrast_shown": self.contrast_shown,
            "model_calls": self.issue.model_calls,
            "expected": self.issue.expected != "unknown",
            "actual": self.issue.actual != "unknown",
            "planned_assertions": len(self.plan.assertions),
            "public_nodes": len(self.hints.tests.candidates),
            "control": self.a_test,
            "original_passed": self.a_count,
            "reviews": self.a_reviews,
            "submitted_sha256": digest(diff),
        }


class GuidedABC(CheckedABC):
    """Connect A's grounded evidence to one edit and to B's catalog of visible controls."""

    align = True

    def query(self) -> dict:
        if self._initial_pending and self.hints.follow:
            evidence = [e.text for e in self.issue.evidence if e.kind in {"actual", "expected", "expected_inferred"}]
            note = contrast_note(self.hints.follow.sources, evidence)
            if note:
                self._pending.append(note)
                self.contrast_shown = True
                self.events.record("a_contrast", digest=digest(note), revision=self.hints.tests.revision)
        return super().query()

    def _edit_feedback(self) -> str:
        message = super()._edit_feedback()
        if self.cue_shown or not self._active():
            return message
        cue = evidence_hint(self.issue)
        if not cue and self.issue.actual != "unknown" and self.hints.follow:
            cue = iterator_note(self.hints.follow.sources, self.last_diff)
        if cue:
            self.cue_shown = True
            self.events.record("a_edit_hint", call=self.n_calls, snapshot=self.index)
            message += "\n" + cue
        return message


class CheckedPreview(CheckedABC, PreviewC):
    """Preserve the selected B+C preview protocol when adding A's regression review."""


class GuidedPreview(GuidedABC, PreviewC):
    """Use the same numbered previews for A's aligned controls and one behavior cue."""
