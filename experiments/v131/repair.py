"""Recheck edits outside the agent's worktree, preserving the incumbent on inconclusive evidence."""

import json
from collections.abc import Callable
from pathlib import Path

from experiments.v7.ledger import UNITS_PER_USD
from experiments.v10.sandbox import sandbox
from experiments.v11.checks import apply_source
from experiments.v12.paired import tree
from experiments.v13.cohort import emit, sha
from experiments.v13.run import write_new
from experiments.v131.baseline import inspect
from experiments.v131.diagnose import briefing, observe, passed
from experiments.v131.model import CALLS, TURN_BUDGET, Model131
from experiments.v131.visible import compare, measure
from minisweagent.enhanced.v13.agent import SYSTEM, BudgetAgent
from minisweagent.enhanced.v13.submission import preflight
from minisweagent.enhanced.v121.semantic import semantic_change

INSTRUCTIONS = (
    SYSTEM
    + """
This is a second opinion on a reproduced behavior. Use at most eight turns, including submission.
Read the prior unsuccessful drafts as hypotheses. Verify the real public execution path and preserve surrounding
invariants. Avoid speculative symptom suppression. The edit must work on the first attempt by the user.
Relevant existing tests can be examined with git grep. Edit from the clean checkout by the third turn if possible.
The controller checks your first two different source edits in fresh containers and returns concise feedback.
If the public checks pass, the controller also runs a fixed repository regression sample. Preserve every pass.
Do not target individual tests. Prefer a general fix. SUBMIT when evidence is sufficient."""
)


class VerifiedAgent(BudgetAgent):
    """Provide feedback before the next turn and on an explicit but unsuccessful submit."""

    def __init__(self, model, env, *, check: Callable[[str], dict], **kwargs):
        super().__init__(model, env, system_template=INSTRUCTIONS, **kwargs)
        self.check = check
        self.reviewed: dict[str, dict] = {}

    def feedback(self, patch: str) -> dict | None:
        key = sha(patch.encode())
        if key not in self.reviewed and len(self.reviewed) < 2:
            self.reviewed[key] = self.check(patch)
        return self.reviewed.get(key)

    def _notice(self) -> str:
        notice = super()._notice()
        if self._candidate and (result := self.feedback(self._candidate)):
            notice += "\nIndependent current-edit checks: " + json.dumps(result)
            if result["eligible"]:
                notice += "\nAll required checks passed. Submit the unchanged edit now."
        return notice

    def _submit(self, raw: str | None) -> dict:
        _, patch = preflight(self.env, expected_head=self._head, explicit=raw)
        result = self.feedback(patch) if patch else None
        if result and not result["eligible"]:
            self._refused = True
            self._candidate = ""
            self.events.append({"turn": self.n_calls, "submission": "behavior_rejected"})
            return {
                "output": "Unresolved behavior. Correct then SUBMIT, or ABSTAIN. " + json.dumps(result),
                "returncode": 1,
                "exception_info": "",
            }
        return super()._submit(raw)


def inspect_patch(row: dict, patch: str, plan: dict, folder: Path) -> dict:
    folder.mkdir(parents=True)
    write_new(folder / "candidate.patch", patch.encode())
    with sandbox(row) as env:
        head = row["base_commit"]
        if not semantic_change(env, patch, expected_head=head):
            return {"eligible": False, "reason": "invalid_or_no_semantic_change"}
        apply_source(env, patch, head)
        env.execute({"command": "git add -u --"})
        candidate_tree = tree(env)
    evidence = observe(row, patch, plan, folder / "behavior", trace=True)
    if not passed(evidence):
        return {"eligible": False, "reason": "behavior", "checks": evidence}
    earlier = inspect(row)["tests"]
    outcomes = measure(row, patch, folder / "visible")
    results = compare(earlier["base"], earlier["current"], outcomes)
    return {
        "eligible": results["allowed"],
        "reason": "verified" if results["allowed"] else "regression",
        "checks": evidence,
        "tree": candidate_tree,
        "regressions": results["regressions"][:8],
        "restored": len(results["restored"]),
    }


def solve(row: dict, plan: dict, status: dict, model: Model131, dest: Path) -> tuple[str, dict]:
    case = row["instance_id"]
    remaining = (TURN_BUDGET - model.budget.case_units(case)) / UNITS_PER_USD

    def check(patch: str) -> dict:
        folder = dest / "reviews" / sha(patch.encode())
        result = inspect_patch(row, patch, plan, folder)
        emit(folder / "decision.json", result)
        return result

    with sandbox(row) as env:
        agent = VerifiedAgent(
            model,
            env,
            check=check,
            turn_budget=remaining,
            step_limit=CALLS["repair"],
            structured_issue=False,
            local_issue_analysis=False,
            visible_test_feedback=False,
            cost_limit=remaining,
            wall_time_limit_seconds=360,
            output_path=None,
        )
        response = agent.run(task=briefing(row, plan, status, inspect(row)["lost"]))
    raw = response.get("submission", "") or ""
    info = {"status": response["exit_status"], "events": agent.events, "origin": response.get("submission_origin")}
    if not raw.strip():
        return "", info
    if info["status"] != "Submitted" and (
        info["origin"] != "checkpoint" or sha(raw.encode()) != agent.checkpoints.get("sha256")
    ):
        raise ValueError("Unexpected submission origin")
    with sandbox(row) as fresh:
        mode, patch = preflight(fresh, expected_head=row["base_commit"], explicit=raw)
    return patch, info | {"preflight": mode}
