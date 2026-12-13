"""Let the model explicitly submit a tracked patch it has already seen."""
import re
from dataclasses import dataclass, field

from minisweagent.config import builtin_config_dir, get_config_from_spec

from .validator import PatchError
from .visible_check import GIT_DIFF, HEREDOC, TESTBED, replayable_check

SUBMISSION = """
## Submission

C shows a numbered preview of the current production diff after edits. Review the exact
changes, verify the issue through the public API and check for regressions. Remove unrelated
edits, generated files, helpers, tests and binary changes. A preview confirms patch validity only.
When satisfied, send a single bash tool call containing C_SUBMIT followed by the latest
preview number, for example C_SUBMIT 2. Do not create patch.txt for a numbered preview.
Submission is terminal. If the patch is too long to preview, follow the fallback instructions.
</instructions>
"""
PREVIEW_LIMIT = 4000
EMPTY_LIMIT = 8
NO_PATCH = ("No tracked source edit exists. There is no preview 0. Reading git diff or describing a fix "
            "cannot change a file. Use bash to edit the production source, verify the behavior, then "
            "submit the numbered preview.")
NATIVE_COMMAND = "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt"


def preview_template(template: str) -> str:
    """Only switch the submission instructions in the stock benchmark template."""
    stock = get_config_from_spec(builtin_config_dir / "benchmarks" / "swebench.yaml")["agent"]["instance_template"]
    before, marker, after = template.partition("\n## Submission\n")
    if template == stock and marker and NATIVE_COMMAND in after:
        return before + SUBMISSION
    return template


REQUEST = re.compile(r"C_SUBMIT[ \t]+([0-9]{1,4})")


def restore_request(command: str) -> tuple[int, str] | None:
    """Recognize explicit snapshot recovery after an optional workspace prefix and literal inspection."""
    command = TESTBED.sub("", command.strip(), count=1)
    prefix, joiner, directive = command.rpartition("&&")
    prefix = prefix.rstrip(" \t")
    if joiner and not GIT_DIFF.fullmatch(prefix):
        return None
    if match := re.fullmatch(r"C_RESTORE[ \t]+([0-9]{1,4})", directive.lstrip(" \t")):
        return int(match[1]), prefix
    return None


def submit_request(actions: list[dict]) -> tuple[int, str] | None:
    """Only a literal git diff may be chained to a terminal request. Return probes for review."""
    for action in actions:
        command = TESTBED.sub("", action["command"].strip(), count=1)
        if not re.search(r"(?:^|[;&|\n])\s*C_SUBMIT(?=$|[ \t;&\n])", command):
            continue
        if len(actions) == 1:
            if match := REQUEST.fullmatch(command):
                return int(match[1]), ""
            prefix, _, directive = command.rpartition("&&")
            prefix = prefix.rstrip(" \t")
            if GIT_DIFF.fullmatch(prefix) and (match := REQUEST.fullmatch(directive.lstrip(" \t"))):
                return int(match[1]), prefix
            prefix, _, directive = command.rpartition("\n")
            if (HEREDOC.fullmatch(prefix) and (match := REQUEST.fullmatch(directive.strip()))
                    and replayable_check(prefix)[0] == prefix):
                return int(match[1]), prefix
        raise PatchError("No commands ran. C handles submission before bash starts. "
                         "Use one bash tool call with only C_SUBMIT and the current preview number.")
    return None


def empty_inspection(command: str, result: dict) -> bool:
    if result["returncode"] != 0 or result["output"].strip():
        return False
    parts = TESTBED.sub("", command.strip(), count=1).split("&&")
    return all(GIT_DIFF.fullmatch(s.strip()) or s.strip() in {"git status --short", "git status --porcelain"}
               for s in parts)


@dataclass
class RejectedEdit:
    diff: str
    reason: str
    previous: int
    progress: int
    seen: set[tuple[str, int, str]] = field(default_factory=set)

    def observe(self, call: int, signature: tuple[str, int, str]) -> None:
        if signature not in self.seen:
            self.seen.add(signature)
            self.progress = call

    def stalled(self, call: int) -> bool:
        return call - self.progress >= EMPTY_LIMIT

    def hint(self) -> str:
        restore = (f" To discard all tracked edits since the previous snapshot, send C_RESTORE {self.previous} alone."
                   if self.previous else "")
        return (f"Tracked edits were rejected ({self.reason}). Inspect git diff HEAD. Fix the rejected changes "
                "and undo any edits to protected files before rechecking. Repeating the check cannot save a patch."
                + restore)


@dataclass
class Preview:
    number: int = 0
    call: int = 0
    complete: bool = False
    idle_call: int = 0
    idle_steps: int = 0

    def missing(self, call: int) -> str:
        """Any other tool call breaks the streak, including reading source or running a check."""
        if call != self.idle_call:
            self.idle_steps = self.idle_steps + 1 if call == self.idle_call + 1 else 1
            self.idle_call = call
        return NO_PATCH

    def stalled(self, call: int) -> bool:
        return self.idle_call == call and self.idle_steps >= EMPTY_LIMIT

    def show(self, number: int, call: int, diff: str) -> str:
        if number == self.number:
            return ""
        self.number, self.call = number, call
        self.complete = number > 0 and bool(diff.strip()) and len(diff) <= PREVIEW_LIMIT
        if not number:
            return ""
        if not self.complete:
            return ("\nC fallback for a long patch. Write git diff HEAD -- <edited source paths> > patch.txt, "
                    "inspect patch.txt, then submit in a separate call with exactly: " + NATIVE_COMMAND)
        return f"\nC preview {number}. Verify behavior before using C_SUBMIT {number} in a later call.\n{diff}"

    def permits(self, requested: int, current: int, call: int) -> bool:
        return self.complete and requested == self.number == current and call > self.call
