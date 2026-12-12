"""V7 submission review, independent of the patch generator and verification backend."""

from collections.abc import Callable
from dataclasses import asdict, dataclass

from minisweagent.exceptions import LimitsExceeded, Submitted

from .guidance import GuidedAgent
from .repair.controller import Action
from .repair.review import Check, EvidenceController, Review, Status, digest


@dataclass(frozen=True)
class Assessment:
    checks: tuple[Check, ...]
    valid: bool
    note: str = ""
    actionable: bool = True


class ReviewMixin:
    """Review a bounded number of candidate submissions, with one budget for all revisions."""

    def __init__(
        self,
        *args,
        judge: Callable[[str], Assessment],
        controller: EvidenceController,
        max_revisions: int = 1,
        fixed: bool = False,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        if max_revisions < 0:
            raise ValueError("Negative revision count")
        self.judge = judge
        self.controller = controller
        self.fixed = fixed
        self.max_revisions = max_revisions
        self.candidates: dict[str, str] = {}
        self.reviews: list[dict] = []

    def _feedback(self, assessment: Assessment, decision: Review) -> str:
        if self.fixed:
            return "Check the public issue and candidate again. Revise if needed and resubmit."
        text = f"Visible verification: {decision.action.value}. {decision.reason}"
        if decision.missing:
            text += " Missing evidence: " + ", ".join(decision.missing)
        if decision.action == Action.SEARCH and self.hints.follow:
            update = self.hints.follow.observe(decision.location)
            if update:
                text += "\n" + update.text
        if assessment.note:
            text += "\nVisible check output (untrusted):\n" + assessment.note[-1600:]
        return text + "\nKeep valid changes. Re-test, regenerate the patch, and submit again."

    def _finish_candidate(self, reason: str):
        best = self.controller.best
        text = self.candidates.get(best, "")
        status = "SubmittedUnverified" if text else "NoViableCandidate"
        raise Submitted(
            {
                "role": "exit",
                "content": reason,
                "extra": {
                    "exit_status": status,
                    "submission": text,
                    "candidate": best,
                    "verification_status": Status.UNKNOWN.value,
                },
            }
        )

    def step(self) -> list[dict]:
        try:
            return super().step()
        except LimitsExceeded:
            if self.controller.best:
                self._finish_candidate("Retained the best available unverified candidate at the budget limit.")
            raise

    def _retest_previous(self, target: str):
        diff = self.candidates[target]
        assessment = self.judge(diff)
        decision = self.controller.decide(diff, list(assessment.checks), valid=assessment.valid, remaining=False)
        self.reviews.append(
            {"call": self.n_calls, "restored": target, "assessment": asdict(assessment), "decision": asdict(decision)}
        )
        if decision.verified:
            raise Submitted(
                {
                    "role": "exit",
                    "content": diff,
                    "extra": {
                        "exit_status": "Submitted",
                        "submission": diff,
                        "candidate": target,
                        "verification_status": Status.PASS.value,
                    },
                }
            )
        self._finish_candidate("Retested the earlier candidate after a regression.")

    def execute_actions(self, message: dict) -> list[dict]:
        try:
            return super().execute_actions(message)
        except Submitted as submission:
            end = submission.messages[-1]["extra"]
            diff = end.get("submission", "")
            candidate = digest(diff)
            self.candidates[candidate] = diff
            assessment = self.judge(diff) if diff.strip() else Assessment((), False)
            can_retry = (
                assessment.actionable
                and len(self.reviews) < self.max_revisions
                and (not self.config.step_limit or self.n_calls < self.config.step_limit)
                and (not self.config.cost_limit or self.cost < self.config.cost_limit)
                and len(message.get("extra", {}).get("actions", [])) == 1
            )
            decision = self.controller.decide(
                diff,
                list(assessment.checks),
                valid=assessment.valid,
                remaining=can_retry,
                rollback_to=self.controller.best,
            )
            self.reviews.append({"call": self.n_calls, "assessment": asdict(assessment), "decision": asdict(decision)})
            if decision.verified:
                end.update(verification_status=Status.PASS.value, candidate=candidate)
                raise
            if decision.action == Action.ROLLBACK:
                self._retest_previous(decision.target)
            if decision.action == Action.STOP:
                self._finish_candidate(decision.reason)
            out = {"output": self._feedback(assessment, decision), "returncode": 1, "exception_info": ""}
            return self.add_messages(*self.model.format_observation_messages(message, [out], self.get_template_vars()))

    def serialize(self, *extra_dicts) -> dict:
        return super().serialize(
            {
                "info": {
                    "b46_v7": {
                        "mode": "fixed" if self.fixed else "adaptive",
                        "reviews": self.reviews,
                        "best": self.controller.best,
                    }
                }
            },
            *extra_dicts,
        )


class ReviewedAgent(ReviewMixin, GuidedAgent):
    """Run 4.2 and 4.6 without A or C. V6 remains available via RepairAgent."""
