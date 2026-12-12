import re

from ..contracts import TestResult
from .log_parser import FAIL, PASS, ParsedLog


def classify(result: TestResult, parsed: ParsedLog) -> tuple[str, str, list[str]]:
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
