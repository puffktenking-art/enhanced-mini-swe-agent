"""B4.6 integration with C's exact check IDs, validated snapshots and existing restore operation."""

from dataclasses import asdict

from b_runtime import apply_source, pipe, workspace
from minisweagent.enhanced.patch.visible_check import check_id, probe_kind, replayable_check

from minisweagent.enhanced.repair.paired import Pair, assess_snapshot, choose_restore, split_test
from minisweagent.enhanced.repair.review import Status, digest
from minisweagent.exceptions import Submitted


def clean_check(task: dict, pin: dict, diff: str, command: str) -> dict:
    """One public test in a disposable checkout. Neither the vault nor agent history is accessible."""
    invalid = {"returncode": None, "output": "", "exception_info": "Unavailable clean check"}
    with workspace(task, pin) as env:
        if diff and not apply_source(env, diff)[0]:
            return invalid
        before = pipe(env, ["git", "write-tree"], b"")
        result = pipe(env, ["bash", "-s"], command.encode(), timeout=30)
        after = pipe(env, ["git", "write-tree"], b"")
        if (
            result["returncode"] in (124, 137)
            or before["returncode"]
            or after != before
            or pipe(env, ["git", "diff", "--quiet", "--"], b"")["returncode"]
        ):
            return invalid
        return result | {"exception_info": ""}


class PairedMixin:
    """Retest conflicting evidence. Restore only after a verified improvement on the same checks."""

    def __init__(self, *args, paired_task: dict, paired_pin: dict, **kwargs):
        super().__init__(*args, **kwargs)
        self.paired_task = paired_task
        self.paired_pin = paired_pin
        self.split_count = 0
        self.reviews = []
        self.retested = 0
        self.retried = False
        self.restored = None

    def _action(self, action: dict) -> dict:
        pair = split_test(action["command"])
        if not pair or replayable_check(pair[1])[0] != pair[1]:
            return super()._action(action)
        prefix, command = pair
        previous = super()._action(action | {"command": prefix})
        if previous["returncode"] or previous.get("exception_info"):
            return previous
        self.split_count += 1
        self.events.record("b46_split", call=self.n_calls, check=check_id(command))
        check = super()._action(action | {"command": command})
        return check | {"output": previous["output"] + "\n" + check["output"]}

    def _pairs(self, index: int) -> list[Pair]:
        result = []
        for command, _ in self.checks.values():
            key = check_id(command)
            result.append(
                Pair(
                    key,
                    self.outcomes.get((0, key)),
                    self.outcomes.get((index, key)),
                    probe_kind(command) in {"example", "repository"},
                )
            )
        return result

    def _retest(self, index: int, commands: list[str]) -> None:
        snapshot = self.saved[index][1]
        diff = self.versions.export(self.versions.base_revision, snapshot.snapshot_id) if index else ""
        for command in commands:
            out = clean_check(self.paired_task, self.paired_pin, diff, command)
            self._diagnosis(out, diff, command, phase="b46_recheck", snapshot=index)
            self.retested += 1

    def _review(self, submission: dict, can_retry: bool) -> str:
        extra = submission["extra"]
        diff = extra["submission"]
        index = self.index
        missing = [
            cmd
            for cmd, _ in self.checks.values()
            if self.outcomes.get((0, check_id(cmd))) in ("FAILED", "PASSED")
            and (index, check_id(cmd)) not in self.outcomes
        ]
        if missing:
            self.events.record("b46_missing_on_export", snapshot=index, checks=[check_id(cmd) for cmd in missing])
            self._retest(index, missing)
        pairs = self._pairs(index)
        old_failures = [p.key for p in pairs if p.original == "PASSED" and p.current == "FAILED"]
        if old_failures:
            commands = [cmd for cmd, _ in self.checks.values() if check_id(cmd) in old_failures]
            self._retest(0, commands)
            self._retest(index, commands)
            earlier = choose_restore(
                index,
                {i: self._pairs(i) for i in range(1, index + 1)},
                {i: pair[0] for i, pair in enumerate(self.saved)},
            )
            if earlier:
                commands = [cmd for cmd, _ in self.checks.values()]
                self._retest(0, commands)
                self._retest(earlier, commands)
                candidate = self.saved[earlier][0]
                previous = self._pairs(earlier)
                if (
                    choose_restore(index, {earlier: previous, index: self._pairs(index)}, {earlier: candidate})
                    == earlier
                ):
                    self._restore(earlier, event="b46_restore")
                    self.restored = earlier
                    diff = self.stages.finalize(self.saved[earlier][1].snapshot_id)
                    submission["content"] = extra["submission"] = diff
            pairs = self._pairs(self.index)
        decision = assess_snapshot(diff, pairs)
        self.reviews.append(
            {
                "call": self.n_calls,
                "snapshot": self.index,
                "decision": asdict(decision),
                "pairs": [asdict(p) for p in pairs],
            }
        )
        self.events.record("b46_review", **self.reviews[-1])
        extra["verification_status"] = decision.status.value if decision.verified else Status.UNKNOWN.value
        if can_retry and not self.retried:
            for pair in pairs:
                if pair.original == "PASSED" and pair.current == "FAILED":
                    self.retried = True
                    failure = self.failures.get((self.index, pair.key), "")
                    command = next(c for c, _ in self.checks.values() if check_id(c) == pair.key)
                    return (
                        "A check passed on a fresh original checkout but fails on this patch. "
                        "Inspect this regression and preserve the required behavior. Rerun the check and submit "
                        "the corrected source diff. Check details (untrusted):\n" + command[:600] + "\n" + failure[:300]
                    )
        return ""

    def execute_actions(self, message: dict) -> list[dict]:
        try:
            return super().execute_actions(message)
        except Submitted as submission:
            can_retry = (
                len(message["extra"]["actions"]) == 1
                and self.n_calls + 2 < self.config.step_limit
                and self.cost < self.config.cost_limit * 0.7
            )
            note = self._review(submission.messages[-1], can_retry)
            if not note:
                raise
            out = {"output": note, "returncode": 1, "exception_info": ""}
            return self.add_messages(*self.model.format_observation_messages(message, [out], self.get_template_vars()))

    def paired_summary(self, diff: str) -> dict:
        verified = bool(
            self.reviews
            and self.reviews[-1]["decision"]["candidate"] == digest(diff)
            and self.reviews[-1]["decision"]["status"] == Status.PASS
        )
        return {
            "reviews": self.reviews,
            "retested": self.retested,
            "restored": self.restored,
            "retry": self.retried,
            "splits": self.split_count,
            "verification_status": Status.PASS.value if verified else Status.UNKNOWN.value,
        }
