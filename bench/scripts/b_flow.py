"""Bound the cost of an unproductive loop while keeping the selected C revision auditable."""

from minisweagent.enhanced.patch.validator import PatchError

from minisweagent.enhanced.repair.progress import SUBMIT
from minisweagent.enhanced.repair.stall import StallWindow
from minisweagent.enhanced.repository.v4.state import owner_note
from minisweagent.exceptions import LimitsExceeded, Submitted


class FlowMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.owner_shown = False
        self.stall = StallWindow()
        self.recovered = ""

    def _edit_feedback(self) -> str:
        feedback = super()._edit_feedback()
        if not self.owner_shown:
            note = owner_note(self.hints.follow, self.hints.links, self.hints.text, self.last_diff)
            if note:
                self.events.record("b42_owner", call=self.n_calls, snapshot=self.index)
                self.owner_shown = True
                feedback += "\n" + note
        return feedback

    def _active(self) -> bool:
        return bool(self.index and self.last_diff and self.last_diff == self.saved[self.index][0])

    def _review(self, submission: dict, can_retry: bool) -> str:
        note = super()._review(submission, can_retry)
        if not note and any(p.original == "PASSED" and p.current == "FAILED" for p in self._pairs(self.index)):
            self.events.record("b46_block_regression", call=self.n_calls, snapshot=self.index)
            submission["content"] = ""
            submission["extra"].update(exit_status="ConfirmedRegression", submission="")
        return note

    def _recover(self, reason: str) -> None:
        """Only an unchanged, applicable snapshot with no outstanding failed checks is eligible."""
        if not self._active():
            return
        if any(v == "FAILED" for (i, _), v in self.outcomes.items() if i == self.index):
            return
        if any(p.current != "PASSED" for p in self._pairs(self.index)):
            return
        try:
            if self._diff() != self.last_diff:
                return
            diff = self.stages.finalize(self.saved[self.index][1].snapshot_id)
        except PatchError:
            return
        if not diff.strip() or diff != self.last_diff:
            return
        extra = {"submission": diff, "exit_status": "SubmittedUnverified"}
        submission = {"role": "exit", "content": diff, "extra": extra}
        self._review(submission, can_retry=False)
        if extra["verification_status"] == "pass":
            extra["exit_status"] = "SubmittedVerified"
        self.recovered = reason
        self.events.record(
            "b46_recover",
            call=self.n_calls,
            snapshot=self.index,
            reason=reason,
            verification_status=extra["verification_status"],
        )
        raise Submitted(submission)

    def step(self) -> list[dict]:
        repeated = self.progress_guard and any(
            e["step"] > self.stall.last and e["reason"] == "repeated_action" for e in self.progress_guard.events
        )
        action = self.stall.observe(
            self.n_calls, len(self.saved) - 1, self.outcomes, active=self._active(), repeated=bool(repeated)
        )
        if action == "stalled":
            self._recover(action)
        elif action == "warn":
            self.events.record("b46_stall_warning", call=self.n_calls, snapshot=self.index)
            note = (
                "No new edit or check result in six calls. Fix a known failure or run one focused assertion. "
                "If ready, prepare patch.txt with git diff HEAD > patch.txt. " + SUBMIT
            )
            self.add_messages(self.model.format_message(role="user", content=note, extra={"source": "b46_stall"}))
        try:
            return super().step()
        except LimitsExceeded as error:
            self._recover(error.messages[-1]["extra"]["exit_status"])
            raise

    def paired_summary(self, diff: str) -> dict:
        return super().paired_summary(diff) | {
            "owner_shown": self.owner_shown,
            "stall_warning": self.stall.warned,
            "recovered": self.recovered,
        }
