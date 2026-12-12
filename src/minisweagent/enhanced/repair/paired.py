"""Conservative handling of paired checks on immutable snapshots."""

import re
from dataclasses import dataclass

from .review import Check, EvidenceController, Kind, Review, Status, digest

# Only split independent commands known not to change the shell state.
READ_PATCH = re.compile(
    r"""(?:git diff(?: (?:--|--cached|--staged|--binary|--stat|--check|HEAD|[\w./-]+\.py))*(?: *> *patch\.txt)?"""
    r"""|cat patch\.txt|head(?: -n? *\d{1,4})? patch\.txt"""
    r"""|sed -n (?:'\d+,\d+p'|"\d+,\d+p"|\d+,\d+p) patch\.txt)"""
)
PYTEST = re.compile(r"""(?:python3? -m )?(?:pytest|py\.test) (?:[\w:./=\[\] -]|'[\w.:() -]+'|"[\w.:() -]+")+""")
DIVIDER = re.compile(r"""printf '(?:\\n|[-= ]){1,40}'""")
INLINE = re.compile(r"""python3?(?: -)? *<< *(['"])([A-Za-z_]\w{0,30})\1""")


def split_test(command: str) -> tuple[str, str] | None:
    """Split a patch preview from a final test. C must also validate the complete test."""
    if len(command) > 4096 or "\r" in command:
        return None
    first, separator, body = command.rstrip("\n").partition("\n")
    parts = [p.strip() for p in first.split("&&")]
    if parts[0] == "cd /testbed":
        parts = parts[1:]
    if len(parts) < 2 or not READ_PATCH.fullmatch(parts[0]):
        return None
    if not all(READ_PATCH.fullmatch(p) or DIVIDER.fullmatch(p) for p in parts[1:-1]):
        return None
    test = parts[-1]
    if separator:
        doc = INLINE.fullmatch(test)
        source, _, end = body.rpartition("\n")
        if not doc or doc[2] != end or end in source.splitlines() or "assert " not in source:
            return None
        test += separator + body
    elif not PYTEST.fullmatch(test) or not (".py" in test or "::" in test):
        return None
    return " && ".join(parts[:-1]), test


@dataclass(frozen=True)
class Pair:
    key: str
    original: str | None
    current: str | None
    behavioral: bool

    def check(self, candidate: str) -> Check:
        status = {"PASSED": Status.PASS, "FAILED": Status.FAIL}
        before = status.get(self.original, Status.UNKNOWN)
        after = status.get(self.current, Status.UNKNOWN)
        if Status.UNKNOWN in (before, after):
            kind = Kind.TEST_ERROR
        elif before == Status.PASS:
            kind = Kind.REGRESSION
        elif self.behavioral:
            kind = Kind.BEHAVIOR
        else:
            kind = Kind.SMOKE
        return Check(
            "control" if kind == Kind.REGRESSION else self.key, candidate, self.key, self.key, before, after, kind
        )


def assess_snapshot(diff: str, pairs: list[Pair]) -> Review:
    """One control and a reproduced issue are required. Unpaired or conflicting checks block verification."""
    if len({p.key for p in pairs}) != len(pairs) or any(not p.key for p in pairs):
        raise ValueError("Expected distinct check inputs")
    checks = [p.check(digest(diff)) for p in pairs]
    required = {"issue"}
    if any(c.kind == Kind.TEST_ERROR or c.kind == Kind.SMOKE and c.after != Status.PASS for c in checks):
        required.add("consistent evidence")
    controller = EvidenceController(requirements=frozenset(required), regressions=frozenset({"control"}))
    return controller.decide(diff, checks, remaining=False)


def choose_restore(selected: int, outcomes: dict[int, list[Pair]], patches: dict[int, str]) -> int | None:
    """Consider only fully verified earlier snapshots, never compare unpaired or stale command sets."""
    current = outcomes.get(selected, [])
    if not any(p.original == "PASSED" and p.current == "FAILED" for p in current):
        return None
    inputs = {(p.key, p.original, p.behavioral) for p in current}
    for index in sorted((i for i in outcomes if 0 < i < selected), reverse=True):
        pairs = outcomes[index]
        if {(p.key, p.original, p.behavioral) for p in pairs} != inputs:
            continue
        if assess_snapshot(patches[index], pairs).verified:
            return index
    return None
