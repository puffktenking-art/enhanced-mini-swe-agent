"""4.6.1 Test Qualification: static preflight and setup/interface failure detection."""
import ast
import re
import shlex

from a7lite.evidence import is_setup_crash
from a7lite.issue.quality import validate_probe

FRAME_RE = re.compile(r'File "([^"]+)", line (\d+), in ([^\r\n]+)')
EXC_LINE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*(?:Error|Exception)):\s*(.+)$", re.M)
PYTEST_FLAGS_WITH_ARG = {"-k", "-m", "-c", "-o", "-W", "-n", "--rootdir", "--tb", "--maxfail"}
BUILTIN_ATTR_RE = re.compile(r"'(?:dict|list|tuple|set|str|int|float|bytes)' object has no attribute")
SIGNATURE_ERR_RE = re.compile(
    r"(?:missing \d+ required positional argument|takes \d+ positional arguments? but \d+ were given|"
    r"got an unexpected keyword argument|object is not callable)"
)
PYTEST_INVALID_RE = re.compile(
    r"(?:ERROR:\s*file or directory not found|no tests ran|usage:\s*pytest)",
    re.I,
)


def parse_pytest_targets(body):
    """Extract repository file/directory targets from a pytest argument string."""
    try:
        tokens = shlex.split(body, posix=True)
    except ValueError:
        tokens = body.split()
    targets = []
    skip_next = False
    for tok in tokens:
        if skip_next:
            skip_next = False
            continue
        if tok in PYTEST_FLAGS_WITH_ARG:
            skip_next = True
            continue
        if tok.startswith("-"):
            continue
        base = tok.split("::", 1)[0].replace("\\", "/").lstrip("./")
        if base and ("/" in base or base.endswith(".py")):
            targets.append(base)
    return targets


def check_pytest_targets_exist(body, repo_files):
    """Return an error string if a referenced pytest path is absent from repo_files."""
    if not repo_files:
        return None
    normalized = {p.replace("\\", "/").lstrip("./") for p in repo_files}
    for target in parse_pytest_targets(body):
        prefix = target.rstrip("/") + "/"
        if target not in normalized and not any(p.startswith(prefix) for p in normalized):
            return f"Missing test path in repository: {target}"
    return None


def detect_probe_stages(body):
    """Identify setup, exercise, and assert line numbers in a Python probe."""
    stages = {"setup": [], "exercise": [], "assert": []}
    try:
        tree = ast.parse(body)
    except SyntaxError:
        return stages
    current = None
    tagged = {}
    for idx, line in enumerate(body.splitlines(), 1):
        low = line.strip().lower()
        if low.startswith("#"):
            if any(k in low for k in ("stage", "setup", "exercise", "assert")):
                for key in stages:
                    if key in low:
                        current = key
            continue
        if current and low:
            tagged[idx] = current
    first_assert = next((node.lineno for node in tree.body if isinstance(node, ast.Assert)), None)
    for node in tree.body:
        if node.lineno in tagged:
            stages[tagged[node.lineno]].append(node.lineno)
        elif isinstance(node, ast.Assert):
            stages["assert"].append(node.lineno)
        elif isinstance(node, (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            stages["setup"].append(node.lineno)
        elif first_assert and node.lineno < first_assert:
            stages["setup"].append(node.lineno)
        else:
            stages["exercise"].append(node.lineno)
    return {k: sorted(set(v)) for k, v in stages.items()}


def preflight_check(kind, body, repo_files=None, allowed_packages=None):
    """Validate probe syntax/APIs or pytest target paths before spending a container run."""
    text = (body or "").strip()
    if not text:
        return False, "Empty check body"
    if kind == "probe":
        try:
            ast.parse(text)
        except SyntaxError as exc:
            return False, f"Invalid Python syntax in probe: {exc.msg}"
        if allowed_packages:
            try:
                validate_probe(text, allowed_packages)
            except ValueError as exc:
                return False, str(exc)
        return True, None
    if kind == "pytest":
        if missing := check_pytest_targets_exist(text, repo_files):
            return False, missing
        return True, None
    return False, f"Unsupported check kind: {kind}"


def _probe_local_construction_error(output):
    """True when a non-assertion failure terminates directly inside probe.py without testbed proof."""
    frames = FRAME_RE.findall(output or "")
    if not frames:
        return False
    last_path = frames[-1][0].replace("\\", "/")
    if not last_path.endswith("probe.py") or "/testbed/" in last_path:
        return False
    m = EXC_LINE_RE.findall(output or "")
    if not m:
        return False
    exc_type, msg = m[-1]
    if exc_type == "AssertionError":
        return False
    if exc_type == "TypeError" and SIGNATURE_ERR_RE.search(msg):
        return True
    if exc_type == "AttributeError" and BUILTIN_ATTR_RE.search(msg):
        return True
    if exc_type in {"ValueError", "IndexError"} and "Empty tree" in msg:
        return True
    return False


def qualify_execution(kind, body, result, role, before_result=None):
    """Assess whether an executed check yields valid patch evidence or INVALID_TEST / ENV_ERROR."""
    if not result:
        return False, "ENV_ERROR", "Missing check output"
    status = result.get("status", "unknown")
    output = result.get("output") or ""
    code = result.get("returncode")

    if status == "timeout" or code in {126, 127} or "Timed out" in output:
        return False, "ENV_ERROR", "Check timed out or failed to execute in container"

    if kind == "pytest":
        low = output.lower()
        if code == 4 or PYTEST_INVALID_RE.search(output) or ("collected 0 items" in low and "passed" not in low and "failed" not in low):
            return False, "INVALID_TEST", "Pytest target not found or collected zero tests"
        if status == "fail" and is_setup_crash(output):
            return False, "INVALID_TEST", "Pytest failed during import or collection setup"

    if kind == "probe" and status == "fail":
        if is_setup_crash(output):
            return False, "INVALID_TEST", "Probe crashed during import or test setup"
        # A genuine FAIL -> PASS means the probe exercised a real issue even if it raised in probe.py on base.
        before_fail = before_result is None or before_result.get("status") == "fail"
        if before_fail and _probe_local_construction_error(output):
            return False, "INVALID_TEST", "Probe constructed fixture or called result interface incorrectly"

    if before_result is None:
        if role == "issue" and status == "pass":
            return False, "INVALID_TEST", "Issue check passed on base; it must fail before editing"
        if role == "control" and status == "fail":
            return False, "INVALID_TEST", "Control check failed on base; it must pass before editing"
        if status == "unknown":
            return False, "ENV_ERROR", "Check did not return a pass/fail verdict"

    return True, "VALID", None
