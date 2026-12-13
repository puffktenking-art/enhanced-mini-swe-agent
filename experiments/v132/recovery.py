"""A fresh independently tested source projection for a mixed checkout at a limit."""

import hashlib
import subprocess
from collections.abc import Callable

from minisweagent.enhanced.v13.agent import BudgetAgent
from minisweagent.enhanced.v13.submission import preflight
from minisweagent.enhanced.v101 import admit
from minisweagent.enhanced.v121.semantic import semantic_change


class RecoveryAgent(BudgetAgent):
    """Only the new mixed-edit path requires an external, fail-closed repository check."""

    def __init__(self, model, env, *, verify_source: Callable[[str], bool], **kwargs):
        super().__init__(model, env, **kwargs)
        self.verify_source = verify_source

    def _projection(self) -> str:
        status = self.env.execute({"command": "git status --porcelain=v1 --untracked-files=normal"}, timeout=10)
        lines = status["output"].splitlines()
        if status["returncode"] or not lines or any(line[:3] not in {" M ", "M  ", "MM "} for line in lines):
            return ""
        mode, patch = preflight(self.env, expected_head=self._head)
        if mode != "source_only" or not patch:
            return ""
        # Re-enter the original, stricter checkpoint gate with exactly the projected bytes.
        if admit(self.env, patch, origin="checkpoint", expected_head=self._head) != ("unchanged", patch):
            return ""
        return patch

    def _recover_mixed(self) -> str:
        patch = self._projection()
        if not patch or not semantic_change(self.env, patch, expected_head=self._head):
            return ""
        if self.verify_source(patch) is not True or self._projection() != patch:
            return ""
        return patch

    def add_messages(self, *messages: dict) -> list[dict]:
        if not messages or messages[-1].get("role") != "exit":
            return super().add_messages(*messages)
        last = messages[-1]
        extra = last.get("extra", {})
        if (
            extra.get("exit_status") in {"LimitsExceeded", "TimeExceeded"}
            and not extra.get("submission")
            and self._head
            and not self._refused
            and not self._candidate
            and self.checkpoints.get("status") == "unsafe"
        ):
            try:
                source = self._recover_mixed()
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
                source = ""
            self.events.append({"turn": self.n_calls, "verified_mixed_recovery": bool(source)})
            if source:
                self.checkpoints.update(
                    recovered=True,
                    sha256=hashlib.sha256(source.encode()).hexdigest(),
                    status="verified_source_only",
                    step=self.n_calls,
                )
                replacement = extra | {
                    "submission": source,
                    "submission_origin": "checkpoint",
                    "checkpoint_route": "independently_tested_source",
                }
                messages = (*messages[:-1], last | {"extra": replacement})
        return super().add_messages(*messages)
