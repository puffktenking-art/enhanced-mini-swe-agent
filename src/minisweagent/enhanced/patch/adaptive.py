"""Low-cost steering using only the public issue, production diff and tracked test names."""

import re
from collections.abc import Iterable
from pathlib import PurePosixPath

from ..diagnosis.root_cause import changed_regions

TEST_NAMES = r"^[[:space:]]*(async[[:space:]]+)?def[[:space:]]+test_[a-zA-Z0-9_]+[[:space:]]*\("
TEST_ROW = re.compile(r"[a-f0-9]{40}:([\w./-]+\.py):(\d+):\s*(?:async\s+)?def\s+(test_\w+)\s*\(")
COMMON = {"test", "tests", "self", "with", "this", "that", "from", "when", "return", "none", "true",
          "false", "class", "value", "error", "should", "does", "data", "case", "type", "default"}


def _terms(text: str) -> set[str]:
    parts = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text).lower()
    return set(re.findall(r"[a-z][a-z0-9]{2,}", parts)) - COMMON


def related_tests(issue: str, diff: str, listing: str) -> list[str]:
    """Rank test definitions, requiring a connection to both the change and the request."""
    symbols = _terms(" ".join(re.findall(r"^(?:@@.*?@@|[ +\-])\s*(?:async )?(?:def|class) (\w+)", diff, re.M)))
    modules = _terms(" ".join(PurePosixPath(path).stem for path, _, _ in changed_regions(diff)))
    edits = _terms(" ".join(line[1:] for line in diff.splitlines() if line.startswith(("+", "-"))
                            and not line.startswith(("+++", "---"))))
    request = _terms(issue[:6000])
    ranked = []
    for line in listing.splitlines():
        if not (m := TEST_ROW.match(line)):
            continue
        path, number, name = m.groups()
        words = _terms(name)
        context = words | _terms(PurePosixPath(path).stem)
        if not (context & (modules | symbols | edits) and context & request):
            continue
        score = (5 * len(words & symbols) + 3 * len(words & request) + 2 * len(words & edits)
                 + len(context & modules))
        if score >= 4:
            ranked.append((-score, path, int(number), name))
    return [f"{p}:{n} {name}" for _, p, n, name in sorted(ranked)[:2]]


def stalled_after_rollback(calls: int, progress: int, errors: Iterable[int]) -> bool:
    """Allow eight calls for recovery, even when transient output errors alternate with shell calls."""
    return calls - progress >= 8 and sum(calls - 8 < n <= calls for n in errors) >= 4
