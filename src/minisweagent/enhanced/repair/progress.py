"""Detect failed submission attempts and repeated action/observation pairs without calling a model."""

from collections import deque
from dataclasses import dataclass, field

from .review import digest

MARKER = "COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"
CHECK_GUIDE = (
    "Before editing, reproduce the failure and compare a nearby working case. "
    "Trace where their paths first diverge. Check existing tests and callers for the exact contract, "
    "including return types, boundary values, exceptions, and non-default settings. "
    "Prefer a minimal fix at that divergence. Rerun the same assertions and focused public tests after editing. "
    "Inspect failures and repair regressions before submitting. Keep shell output short. "
    "Run the submission command alone."
)
SUBMIT = f"After checking your final source diff, run exactly this command alone: echo {MARKER} && cat patch.txt"


@dataclass
class ProgressGuard:
    history: deque[str] = field(default_factory=lambda: deque(maxlen=8))
    events: list[dict] = field(default_factory=list)
    has_patch: bool = False

    def observe(self, step: int, command: str, output: str, returncode: int, *, submit: str = SUBMIT) -> str:
        if len(self.events) >= 2 or not command.strip():
            return ""
        self.has_patch |= returncode == 0 and ("patch.txt" in command or "diff --git a/" in output)
        key = digest(repr((command.strip(), returncode, output)))
        self.history.append(key)
        if MARKER in command and any(line.strip() == MARKER for line in output.splitlines()):
            reason = "unrecognized_submission"
            text = "The previous action did not submit. "
            text += ("The marker must be the first output line. " if submit == SUBMIT else "") + submit
        elif self.history.count(key) >= 3:
            reason = "repeated_action"
            text = "You repeated an identical action and observation three times. "
            text += submit if self.has_patch else "Use a different source location or test a specific assumption."
        else:
            return ""
        self.events.append({"step": step, "reason": reason, "observation": key})
        self.history.clear()
        return text


class ProgressMixin:
    def _submission_hint(self, *, prepare: bool = False) -> str:
        return ("If ready, prepare patch.txt with git diff HEAD > patch.txt. " if prepare else "") + SUBMIT

    def __init__(self, *args, progress_guard: bool = True, **kwargs):
        super().__init__(*args, **kwargs)
        self.progress_guard = ProgressGuard() if progress_guard else None

    def execute_actions(self, message: dict) -> list[dict]:
        result = super().execute_actions(message)
        if not self.progress_guard:
            return result
        actions = message.get("extra", {}).get("actions", [])
        for action, obs in zip(actions, result):
            extra = obs.get("extra", {})
            if "returncode" not in extra:
                continue
            note = self.progress_guard.observe(
                self.n_calls,
                action.get("command", ""),
                extra.get("raw_output") or obs.get("content") or "",
                extra["returncode"],
                submit=self._submission_hint(),
            )
            if note:
                self.add_messages(
                    self.model.format_message(role="user", content=note, extra={"source": "b46_progress"})
                )
                break
        return result

    def serialize(self, *extra_dicts):
        events = self.progress_guard.events if self.progress_guard else []
        return super().serialize({"info": {"b46_progress": events}}, *extra_dicts)
