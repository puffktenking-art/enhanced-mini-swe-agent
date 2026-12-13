"""Preserve an eligible source diff when a repair session ends without a submission."""

import hashlib
import re
import subprocess
from typing import Any

from minisweagent import Environment, Model
from minisweagent.enhanced.task_agent import TaskAgent
from minisweagent.enhanced.v10.checkpoint import inspect_candidate

_RECOVERABLE = {"LimitsExceeded", "TimeExceeded", "RepeatedFormatError"}
_CHECK_ERRORS = (OSError, RuntimeError, ValueError, subprocess.SubprocessError)


class CheckpointAgent(TaskAgent):
    """A clean, dedicated checkout is required for automatic recovery. Explicit submissions always win."""

    def __init__(self, model: Model, env: Environment, *, compact_issue: bool = True, **kwargs):
        super().__init__(model, env, **kwargs)
        self.compact_issue = compact_issue
        self._head = ""
        self._candidate = ""
        self.checkpoints: dict[str, Any] = {}

    def run(self, task: str = "", **kwargs) -> dict:
        self._head = ""
        self._candidate = ""
        self.issue = None
        self.issue_usage = {}
        self.checkpoints = {"status": "disabled", "changes": 0, "recovered": False}
        try:
            base = self.env.execute(
                {"command": "git diff --quiet --no-ext-diff HEAD -- && git rev-parse --verify HEAD"}, timeout=5
            )
            head = base["output"].strip()
            if base["returncode"] == 0 and re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", head):
                self._head = head
                self.checkpoints["status"] = "clean"
        except _CHECK_ERRORS:
            self.checkpoints["status"] = "unavailable"
        return super().run(task=task, **kwargs)

    def get_template_vars(self, **kwargs) -> dict[str, Any]:
        values = super().get_template_vars(**kwargs)
        if self.compact_issue and self.issue and not self.config.local_issue_analysis:
            # Keep the full analysis in the trajectory. Send the issue only once plus a small search hint.
            hints = [*self.issue.paths[:2], *self.issue.symbols[:4]]
            hint = ", ".join(dict.fromkeys(hints))[:160]
            values["task"] = self.issue.raw_issue + (f"\nSearch hints (verify): {hint}" if hint else "")
        return values

    def _observe(self) -> None:
        if not self._head:
            return
        try:
            status, patch = inspect_candidate(self.env, expected_head=self._head)
        except _CHECK_ERRORS:
            status, patch = "unsafe", ""
        self.checkpoints["status"] = status
        if status == "valid" and patch:
            if patch != self._candidate:
                self.checkpoints["changes"] += 1
                self.checkpoints["step"] = self.n_calls
                self._candidate = patch
        elif status != "invalid":
            # Never revive a deliberate revert, an unrelated tree, or an uninspectable change.
            self._candidate = ""
            self.checkpoints.pop("step", None)

    def execute_actions(self, message: dict) -> list[dict]:
        outputs = super().execute_actions(message)
        self._observe()
        return outputs

    def add_messages(self, *messages: dict) -> list[dict]:
        if messages and messages[-1].get("role") == "exit" and self._candidate:
            last = messages[-1]
            extra = last.get("extra", {})
            if extra.get("exit_status") in _RECOVERABLE and not extra.get("submission"):
                # Recheck before DefaultAgent saves its final message. Never call the model here.
                self._observe()
                if self._candidate:
                    self.checkpoints.update(recovered=True, sha256=hashlib.sha256(self._candidate.encode()).hexdigest())
                    recovered = extra | {"submission": self._candidate, "submission_origin": "checkpoint"}
                    messages = (*messages[:-1], last | {"extra": recovered})
        return super().add_messages(*messages)

    def serialize(self, *extra_dicts) -> dict:
        return super().serialize({"member_a_checkpoint": dict(self.checkpoints)}, *extra_dicts)
