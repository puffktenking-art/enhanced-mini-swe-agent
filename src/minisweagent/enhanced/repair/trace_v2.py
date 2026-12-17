"""Opt-in B-Trace policy for short budgets. Keep the original model transcript for auditing."""

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from hashlib import sha256

from .adaptive import EMPTY, AdaptiveTraceAgent, Pace
from .progress import MARKER, SUBMIT

TRACE_V2 = "B-Trace-Adaptive-V2"
PLAN = (
    "Use a short repair cycle. Aim to edit production code within 10 calls. Batch reads. "
    "Before editing, if feasible, write /tmp/issue_check.py with runnable assertions for the expected value, "
    "type or exception and a neighboring case. The harness runs this file on creation and after changes. "
    "Keep it unchanged, offline and side-effect free. Do not spend more than two calls building it. "
    "A lack of exceptions alone is weak evidence. Verify a nearby public test, then prepare, inspect and "
    "submit the patch in three separate calls. Do not keep exploring after the checks pass."
)
PREPARE = "Prepare patch.txt from the production diff now, inspect it next, then submit. " + SUBMIT
PROBE = "/tmp/issue_check.py"


@dataclass
class RepairPace(Pace):
    """Stage reminders by remaining budget and actual tracked changes."""

    duplicate: bool = False
    seen: set[str] = field(default_factory=set)
    last_note: int = 0
    changed_at: int = 0

    def observe(self, step: int, turns: list[tuple[str, str, int]], revision: str | None, left: int) -> str:
        changed = revision is None or revision != self.revision
        self.revision = revision
        if changed:
            self.seen.clear()
            self.changed_at = step
        key = sha256(repr(turns).encode()).hexdigest()
        self.duplicate = bool(revision and turns and key in self.seen)
        if revision and turns and not changed:
            self.seen.add(key)
        if not turns or left <= 0 or not revision:
            return ""
        edited = revision != EMPTY
        sent = [e["reason"] for e in self.events]
        if any(MARKER in cmd for cmd, _, _ in turns) and "submission" not in sent:
            reason, note = "submission", "That command did not submit. " + SUBMIT
        elif edited and any("patch.txt" in cmd and not rc for cmd, _, rc in turns):
            return ""
        elif edited and left <= 4 and "reserve" not in sent:
            reason, note = "reserve", PREPARE
        elif step - self.last_note < 3 and not self.duplicate:
            return ""
        elif not edited and (self.duplicate or step >= 10):
            reason = "draft"
            note = (
                "No tracked source edit yet. Stop repeating searches or building repro scripts. "
                "Use your next call to implement a small, reversible production fix based on current evidence. "
                "You can revise it after running the failing case."
            )
        elif edited and (self.duplicate or left <= 9 or step - self.changed_at >= 5):
            reason = "verify" if "verify" not in sent else "finish"
            note = (
                "The source has changed. Check the expected output and one nearby boundary or regression now. "
                "If a concrete failure remains, address it. Otherwise " + PREPARE
            )
        else:
            return ""
        self.last_note = step
        self.events.append(dict(step=step, reason=reason, remaining=left, edited=edited))
        return f"About {left} calls left. {note}"


@dataclass
class Candidate:
    patch: str
    step: int
    probe: str = "unknown"
    public: str = "unknown"

    @property
    def rank(self) -> tuple[bool, bool, int]:
        return self.probe == "pass", self.public == "pass", self.step


class TraceV2Agent(AdaptiveTraceAgent):
    def __init__(self, *args, capture: Callable, check: Callable, **kwargs):
        super().__init__(*args, **kwargs)
        self.pace = RepairPace()
        self.capture, self.check = capture, check
        self.probe_id = ""
        self.checks: list[dict] = []
        self.candidates: dict[str, Candidate] = {}
        self.omit: set[int] = set()
        self.fallback = ""

    def query(self) -> dict:
        # Omit complete duplicate tool turns from future requests only. Never drop one side of a tool call.
        if not self.omit:
            return super().query()
        full = self.messages
        self.messages = [msg for i, msg in enumerate(full) if i not in self.omit]
        offset = len(self.messages)
        try:
            return super().query()
        finally:
            full.extend(self.messages[offset:])
            self.messages = full

    def _check(self, revision: str) -> None:
        if len(self.checks) >= 5:
            return
        limit = self.config.wall_time_limit_seconds
        if limit and time.time() - self._start_time + 15 >= limit:
            return
        status, digest, detail = self.check(self.env, self.probe_id, revision)
        self.checks.append(dict(step=self.n_calls, revision=revision, status=status, script=digest))
        if revision == EMPTY and status == "fail":
            self.probe_id = digest
            note = (
                "The original source failed this script. Confirm the failure matches the issue, then edit the source."
            )
        elif revision == EMPTY:
            note = "No confirmed failing baseline. Proceed with a source edit and verify manually."
        else:
            self.candidates[revision].probe = status
            note = {
                "pass": "The same script now passes. Verify a neighboring case or focused public test, then submit.",
                "fail": "The same script still fails. Inspect the failing value and revise the production change.",
                "unknown": "No comparable result. Check the expected behavior manually.",
            }[status]
        self.add_messages(
            self.model.format_message(
                role="user", content=f"Issue check: {note}\n{detail}", extra={"source": "v2_issue_check"}
            )
        )

    def execute_actions(self, message: dict) -> list[dict]:
        start = len(self.messages) - 1
        previous = self.pace.revision
        results = super().execute_actions(message)
        actions = message["extra"]["actions"]
        if (
            self.pace.duplicate
            and len(actions) == len(results)
            and self.messages[start] is message
            and self.pace.last_note == self.n_calls
        ):
            self.omit.update(range(start, start + 1 + len(results)))
        revision = self.pace.revision
        if not revision:
            return results
        if revision == EMPTY:
            if not self.candidates and not self.probe_id and any(PROBE in a["command"] for a in actions):
                self._check(revision)
            return results
        if revision != previous and revision not in self.candidates:
            patch = self.capture(self.env, revision)
            if patch:
                self.candidates[revision] = Candidate(patch, self.n_calls)
                if self.probe_id:
                    self._check(revision)
        if revision in self.candidates and revision == previous:
            for action, result in zip(actions, results):
                extra = result.get("extra", {})
                raw = extra.get("raw_output", "")
                if not re.search(r"\bpytest\b", action["command"]):
                    continue
                if re.search(r"\b[1-9]\d* (?:failed|errors?)\b", raw):
                    self.candidates[revision].public = "fail"
                elif extra.get("returncode") == 0 and re.search(r"\b[1-9]\d* passed\b", raw):
                    if self.candidates[revision].public != "fail":
                        self.candidates[revision].public = "pass"
        return results

    def run(self, task: str = "", **kwargs) -> dict:
        final = super().run(task, **kwargs)
        if (
            final["exit_status"] in {"LimitsExceeded", "TimeExceeded", "CostReservationLimit"}
            and not final["submission"]
        ):
            eligible = [k for k, c in self.candidates.items() if "fail" not in (c.probe, c.public)]
            if eligible and self.pace.revision not in (EMPTY, None):
                self.fallback = max(eligible, key=lambda k: self.candidates[k].rank)
                final["submission"] = self.candidates[self.fallback].patch
                final["checkpoint"] = self.fallback
                self.save(self.config.output_path)
        return final

    def serialize(self, *extra_dicts):
        stats = dict(
            checks=self.checks,
            omitted_messages=len(self.omit),
            fallback=self.fallback,
            candidates={k: dict(step=c.step, probe=c.probe, public=c.public) for k, c in self.candidates.items()},
        )
        return super().serialize({"info": {"trace_v2": stats}}, *extra_dicts)
