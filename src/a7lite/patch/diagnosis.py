"""C log parser, error classifier and new-side changed regions, adapted to local checks."""
import re
from dataclasses import dataclass

from dataclasses import field


@dataclass(frozen=True)
class Location:
    path: str
    line: int
    symbol: str


@dataclass
class CheckLog:
    output: str
    returncode: int | None
    statuses: dict = field(default_factory=dict)
    before_status: dict = field(default_factory=dict)
    exception_info: str = ""
    stage: str = "visible_check"

    def raw_log(self):
        return self.output


ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
FRAME = re.compile(r'^\s*File "([^"]+)", line (\d+)(?:, in (.+))?')
PY_LOCATION = re.compile(r"^\s*(.+?\.py):(\d+)(?::\d+)?:\s*(?:in\s+([\w.<>]+))?")
PYTEST = re.compile(r"^(?:FAILED|ERROR)\s+(.+?)(?:\s+-\s+.*)?$")
VERBOSE = re.compile(r"^(.+?::.+?)\s+(?:FAILED|ERROR)(?:\s|$)")
UNIT = re.compile(r"^(?:FAIL|ERROR): (\w+) \(([^)]+)\)")
ERROR_NAME = re.compile(
    r"^(?:E\s+|.*?\.py:\d+(?::\d+)?:\s*|(?:FAILED|ERROR)\s+.+?\s+-\s+)?"
    r"(?:[\w.]+\.)?([A-Za-z_]\w*(?:Error|Exception)|Exception)(?=\s*:|\s*$)"
)
FAIL = {"FAIL", "FAILED", "FAILURE", "ERROR"}
PASS = {"PASS", "PASSED", "OK"}


@dataclass
class ParsedLog:
    failed: list[str]
    locations: list[Location]
    assertions: list[str]
    evidence: list[str]
    types: list[str]
    raw: str


def parse(result: CheckLog) -> ParsedLog:
    failed = [k for k, v in result.statuses.items() if v.upper() in FAIL]
    locations, assertions, evidence, types = [], [], [], []
    seen = set()
    raw = ANSI.sub("", result.raw_log())
    for number, line in enumerate(raw.splitlines(), 1):
        s = line.strip()
        frame = FRAME.match(line) or PY_LOCATION.match(line)
        match = PYTEST.match(s) or VERBOSE.match(s)
        unit = UNIT.match(s)
        if match:
            node = match[1].removeprefix("collecting ").strip()
            if "::" in node or node.endswith(".py"):
                failed.append(node)
        if unit:
            method, owner = unit.groups()
            failed.append(owner if owner.endswith("." + method) else owner + "." + method)
        if frame:
            path, lineno, symbol = frame.groups()
            locations.append(Location(path.replace("\\", "/"), int(lineno), symbol or ""))
        assertion = re.match(r"^(?:E\s+|>\s*)?((?:assert\b|self\.assert\w*\(|AssertionError\b).*)", s)
        if not assertion and match:
            assertion = re.search(r" - ((?:AssertionError\b|assert\b).*)", s)
        if assertion:
            assertions.append(assertion[1])
        error = ERROR_NAME.search(s)
        if error:
            types.append(error[1])
        if (match or unit or frame or assertion or error) and s not in seen:
            seen.add(s)
            evidence.append(f"L{number}: {s[:380]}")
    return ParsedLog(list(dict.fromkeys(failed)), list(dict.fromkeys(locations)), list(dict.fromkeys(assertions)),
                     evidence, types, raw)


def classify(result: CheckLog, parsed: ParsedLog) -> tuple[str, str, list[str]]:
    raw = parsed.raw
    if result.returncode == 124 or re.search(r"\b(?:TimeoutExpired|TimeoutError|timed out|timeout exceeded)\b", raw, re.I):
        kind = "Timeout"
    elif result.exception_info or result.returncode in {126, 127, 137, -1} or re.search(
        r"command not found|Cannot connect to the Docker daemon|No space left on device|no tests (?:ran|collected)|"
        r"permission denied|No module named ['\"]pytest['\"]|\.so(?:\.\d+)*: cannot open shared object file", raw, re.I
    ):
        kind = "EnvironmentError"
    elif parsed.types:
        kind = {"ModuleNotFoundError": "ImportError", "IndentationError": "SyntaxError",
                "TabError": "SyntaxError"}.get(parsed.types[-1], parsed.types[-1])
    elif parsed.assertions and parsed.failed:
        kind = "AssertionError"
    elif result.returncode == 0 and not parsed.failed:
        kind = "Passed"
    elif result.stage == "visible_check" and result.returncode not in (None, 0):
        kind = "CheckFailed"
    else:
        kind = "Unknown"
    if kind in {"EnvironmentError", "Timeout"}:
        return kind, "unknown", []
    # A's per-test status is authoritative when the raw log also mentions that ID.
    failed = [node for node in parsed.failed if result.statuses.get(node, "FAILED").upper() in FAIL]
    regressed = [node for node in failed if result.before_status.get(node, "").upper() in PASS]
    if regressed:
        return kind, "confirmed", regressed
    if failed and all(result.before_status.get(t, "").upper() in FAIL for t in failed):
        return kind, "pre_existing", []
    if (not failed and result.statuses and result.before_status and
            all(result.statuses.get(t, "").upper() in PASS for t, v in result.before_status.items() if v.upper() in PASS)
            and any(v.upper() in PASS for v in result.before_status.values()) and kind == "Passed"):
        return kind, "no_observed_regression", []
    return kind, "unknown", []


def changed_regions(diff: str, *, original=False) -> list[tuple[str, int, int]]:
    """Edited lines on either side of a diff, including the nearest surviving line."""
    regions = []
    path, pos, old_left, new_left = "", 0, 0, 0
    for line in diff.splitlines():
        if old_left or new_left:
            if line.startswith("\\"):
                continue
            if line.startswith(("-", "+")) and path and path != "/dev/null":
                spot = max(1, pos)
                if regions and regions[-1][0] == path and regions[-1][2] + 1 >= spot >= regions[-1][1]:
                    regions[-1] = (path, regions[-1][1], max(spot, regions[-1][2]))
                else:
                    regions.append((path, spot, spot))
            if line.startswith((" ", "-")):
                old_left -= 1
            if line.startswith((" ", "+")):
                new_left -= 1
            if line.startswith((" ", "-") if original else (" ", "+")):
                pos += 1
        elif line.startswith("--- " if original else "+++ "):
            path = line[4:].split("\t")[0].removeprefix("a/" if original else "b/")
        elif hunk := re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line):
            old_left, new_left = int(hunk[2] or 1), int(hunk[4] or 1)
            pos = int(hunk[1] if original else hunk[3])
    return regions
