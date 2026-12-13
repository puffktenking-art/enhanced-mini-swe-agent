import re
from dataclasses import dataclass

from ..contracts import Location, TestResult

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


def parse(result: TestResult) -> ParsedLog:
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
