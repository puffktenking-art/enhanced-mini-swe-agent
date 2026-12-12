"""Run narrowly scoped public issue examples in disposable offline containers."""

import ast
import json
import re
import shlex
import subprocess
import uuid
from dataclasses import dataclass

from minisweagent.enhanced.issue.models import CodeBlock, IssueContext
from minisweagent.enhanced.issue.parser import parse

_PYTHON = {"", "python", "python3", "py", "pycon", "ipython"}
_SUPPORT_IMPORTS = {"array", "collections", "datetime", "decimal", "math", "numpy", "pandas"}
_FORBIDDEN = {
    "breakpoint", "builtins", "compile", "delattr", "eval", "exec", "exit", "getattr", "globals", "input", "locals",
    "open", "popen", "quit", "read_bytes", "read_text", "remove", "rmdir", "setattr", "socket", "spawn", "system",
    "unlink", "urlopen", "vars", "write_bytes", "write_text",
}
_DIAGNOSTIC = re.compile(r"\s*((?:(?:[A-Za-z_]\w*\.)*[A-Za-z_]\w*(?:Error|Exception))(?:: [^\r\n]+)?)\s*")
_VALUE = re.compile(
    r"(?:expected (?:result|output|return value)\s*[:;]\s*|"
    r"(?:the )?(?:result|output|return value|returned value) (?:should|must) be\s+)"
    r"(?P<value>`[^`]+`|True|False|None|-?\d+(?:\.\d+)?)(?P<tail>\.?|, as it was for .+)",
    re.I,
)
_TYPE = re.compile(
    r"(?:the )?(?:result|return value|returned value) (?:should|must) be "
    r"(?:an? |of type )?`?(str|list|dict|tuple|set|int|float|bool|bytes)`?\.?",
    re.I,
)
_OUTPUT_LEAD = re.compile(r"(?:expec(?:t|et)ed (?:output|result)|(?:should|must) (?:print|output|look like))(?:\s*[:;])?", re.I)
_SHELL_PROMPT = re.compile(r"^\s*\$ (?:\S*/)?python(?:[23](?:\.\d+)?)? [\w./-]+\.py(?:\s+\d+(?:\.\d+)?(?:ms|s))?\s*$")


@dataclass(frozen=True)
class Example:
    code: str
    lines: tuple[int, int]
    error: str
    assertion: bool
    output: str | None = None
    assertion_lines: tuple[int, ...] = ()


def _syntax(code: str) -> ast.Module | None:
    try:
        return ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        return None


def _interactive(code: str) -> tuple[str, str] | None:
    lines = code.splitlines()
    first = next((line.strip() for line in lines if line.strip()), "")
    if not re.match(r"^(?:>>>(?: |$)|In \[\d+\]: )", first):
        return None
    statements: list[list[str]] = []
    output: list[str] = []
    traceback = False
    for line in lines:
        if match := re.match(r"^\s*(?:>>>|In \[\d+\]:)(?: (.*))?$", line):
            if match[1]:
                if traceback:
                    break
                statements.append([match[1]])
            continue
        if match := re.match(r"^\s*\.\.\.:?(?: (.*))?$", line):
            if statements:
                statements[-1].append(match[1] or "")
            continue
        if line.lstrip().startswith("Traceback (most recent call last):"):
            traceback = True
        if traceback and line.strip():
            output.append(line)
    chunks: list[str] = []
    for number, statement in enumerate(statements):
        source = "\n".join(statement)
        tree = _syntax(source)
        if not tree or not tree.body:
            return "", ""
        if number < len(statements) - 1 and len(tree.body) == 1 and isinstance(tree.body[0], ast.Expr):
            expr = tree.body[0].value
            if not _is_print(expr):
                source = "_v5_display(" + ast.unparse(expr) + ")"
        chunks.append(source)
    final = _DIAGNOSTIC.fullmatch(output[-1]) if output else None
    return "\n".join(chunks), final[1] if final else ""


def _is_print(expr: ast.AST) -> bool:
    return isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id == "print"


def _imports_and_targets(tree: ast.Module, roots: set[str]) -> set[str]:
    targets: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.AsyncWith, ast.Global, ast.Nonlocal, ast.Raise, ast.Try, ast.While, ast.With)):
            return set()
        if isinstance(node, (ast.Name, ast.Attribute)):
            name = node.id if isinstance(node, ast.Name) else node.attr
            if name.startswith(("__", "_v5_")) or name in _FORBIDDEN:
                # Generated transcript display is the only internal name allowed here.
                if name != "_v5_display":
                    return set()
        if isinstance(node, ast.ImportFrom) and (node.level or any(alias.name == "*" for alias in node.names)):
            return set()
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                root = ((node.module or "") if isinstance(node, ast.ImportFrom) else alias.name).partition(".")[0]
                if root not in roots | _SUPPORT_IMPORTS:
                    return set()
                if root in roots:
                    targets.add(alias.asname or alias.name.partition(".")[0])
    return targets


def _uses_target(expr: ast.AST, targets: set[str]) -> bool:
    return any(isinstance(node, ast.Name) and node.id in targets for node in ast.walk(expr))


def _derived_names(tree: ast.Module, targets: set[str]) -> set[str]:
    for statement in tree.body:
        if isinstance(statement, (ast.Assign, ast.AnnAssign)) and statement.value and _uses_target(statement.value, targets):
            assigned = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
            targets |= {node.id for target in assigned for node in ast.walk(target) if isinstance(node, ast.Name)}
    return targets


def _exact_expectations(issue: IssueContext) -> tuple[tuple[str, object] | None, tuple[int, int] | None]:
    candidates = []
    blocks = {(block.start_line, block.end_line) for block in issue.code_blocks}
    heading = re.compile(r"^\s*(?:#+\s*)?(?:\*\*)?(?:expec(?:t|et)ed (?:behavior|behaviour|result|output))"
                         r"(?:\*\*)?\s*[:;]\s*", re.I)
    for item in issue.evidence:
        lines = (item.start_line, item.end_line)
        if item.kind != "expected" or lines in blocks:
            continue
        statement = item.text.strip()
        match = _VALUE.fullmatch(statement) or _VALUE.fullmatch(heading.sub("", statement))
        if match:
            raw = match["value"]
            try:
                value = ast.literal_eval(raw.strip("`"))
            except (SyntaxError, ValueError, RecursionError):
                if not raw.startswith("`") or not re.fullmatch(r"[\w ,.!?;:'-]+", raw[1:-1]):
                    continue
                value = raw[1:-1]
            if type(value) in {bool, bytes, dict, float, int, list, set, str, tuple, type(None)}:
                candidates.append((("value", value), lines))
        elif match := _TYPE.fullmatch(heading.sub("", statement)):
            candidates.append((("type", match[1].lower()), lines))
    unique_candidates = list(dict.fromkeys((repr(expected), lines) for expected, lines in candidates))
    if len(unique_candidates) == 1:
        return candidates[0]
    return None, None


def _neighbor_error(block: CodeBlock, issue: IssueContext) -> tuple[str, tuple[int, int] | None]:
    lines = issue.raw_issue.splitlines()
    actual_lead = re.compile(r"^(?:traceback|(?:the )?(?:actual|current|observed) (?:output|result))\s*[:;]?\s*$", re.I)
    for index, line in enumerate(lines[block.end_line + 1:], block.end_line + 2):
        text = line.strip()
        if not text or actual_lead.fullmatch(text):
            continue
        text = re.sub(r"^(?:outcome|result|observed error)\s*:\s*", "", text, flags=re.I)
        if match := _DIAGNOSTIC.fullmatch(text.strip("*` ")):
            return match[1], (index, index)
        if text.startswith(("Traceback (most recent call last):", "```", "~~~")):
            nearby = next((candidate for candidate in issue.code_blocks if candidate.start_line == index + 1), None)
            if nearby:
                trace = nearby.code.splitlines()
                start_line = nearby.start_line
            else:
                trace = lines[index - 1:index + 19]
                start_line = index
            if "Traceback (most recent call last):" not in "\n".join(trace):
                break
            errors = [
                (start_line + offset, match[1])
                for offset, value in enumerate(trace)
                if (match := _DIAGNOSTIC.fullmatch(value))
            ]
            if len(errors) == 1:
                number, error = errors[0]
                return error, (number, number)
        break
    return "", None


def _stdout_expectation(issue: IssueContext, script: CodeBlock) -> tuple[str | None, tuple[int, int] | None]:
    lines = issue.raw_issue.splitlines()
    candidates = []
    for block in issue.code_blocks:
        if block.start_line <= script.end_line or block.language.lower() not in {"", "text", "output", "console"}:
            continue
        if "[...]" in block.code or "Traceback (most recent call last):" in block.code:
            continue
        start, end = block.start_line, block.end_line
        lead = next((line.strip(" #*\t") for line in reversed(lines[:start - 2]) if line.strip()), "")
        documented = any(
            item.kind == "expected" and (item.start_line, item.end_line) == (start, end)
            for item in issue.evidence
        )
        if documented or _OUTPUT_LEAD.fullmatch(lead):
            output = block.code.strip("\n").split("\n")
            if output and _SHELL_PROMPT.fullmatch(output[0]):
                output.pop(0)
                start += 1
            if output:
                candidates.append(("\n".join(output) + "\n", (start, end)))
    if len(candidates) == 1:
        return candidates[0]
    return None, None


def plan_example(issue: IssueContext, patch: str) -> Example | None:
    # Reparse public text so inferred model fields cannot become expected values.
    public = parse(issue.raw_issue)
    roots = set()
    for path in re.findall(r"^\+\+\+ b/(.+\.py)$", patch, re.M):
        parts = path.removesuffix(".py").split("/")
        if parts[0] in {"src", "lib"}:
            parts = parts[1:]
        if parts and parts[0] not in {"test", "tests", "setup", "__init__"}:
            roots.add(parts[0])
    scripts = [block for block in public.code_blocks if block.language.lower() in _PYTHON and 0 < len(block.code) <= 3500]
    prepared = []
    for block in scripts:
        if "_v5_" in block.code:
            continue
        interactive = _interactive(block.code)
        code, error = interactive if interactive is not None else (block.code, "")
        tree = _syntax(code)
        if not tree or not tree.body or not (targets := _imports_and_targets(tree, roots)):
            continue
        targets = _derived_names(tree, targets)
        if not any(_uses_target(statement, targets) for statement in tree.body):
            continue
        prepared.append((block, interactive, code, error, tree, targets))
    plans = []
    for block, interactive, code, error, tree, targets in prepared:
        error_lines = None
        if not error:
            error, error_lines = _neighbor_error(block, public)
        lines = [block.start_line, block.end_line]
        if error_lines:
            lines.extend(error_lines)
        final = tree.body[-1]
        output = None
        assertion_lines = tuple(
            statement.lineno for statement in tree.body if isinstance(statement, ast.Assert) and _uses_target(statement, targets)
        )
        # A single public script lets a nearby expectation refer to its final result.
        if len(prepared) == 1 and _uses_target(final, targets):
            expr = final.value if isinstance(final, ast.Expr) else None
            assigned = isinstance(final, ast.Assign) and len(final.targets) == 1 and isinstance(final.targets[0], ast.Name)
            if assigned:
                expr = ast.Name(id=final.targets[0].id, ctx=ast.Load())
            if expr is not None and _is_print(expr):
                expr = expr.args[0] if len(expr.args) == 1 and not expr.keywords else None
            expected, expected_lines = _exact_expectations(public)
            if expected and expected_lines and expr is not None:
                kind, value = expected
                check = (
                    f"_v5_value = ({ast.unparse(expr)})\n"
                    f"assert _v5_matches(_v5_value, {kind!r}, {value!r}), "
                    f"_v5_mismatch(_v5_value, {kind!r}, {value!r})"
                )
                verified_indices = {index for index, statement in enumerate(tree.body) if statement.lineno in assertion_lines}
                verified_indices.add(len(tree.body) + int(assigned))
                tree.body[len(tree.body) if assigned else len(tree.body) - 1:] = ast.parse(check).body
                code = ast.unparse(tree)
                assertion_lines = tuple(ast.parse(code).body[index].lineno for index in sorted(verified_indices))
                lines.extend(expected_lines)
            if not assertion_lines and isinstance(final, ast.Expr):
                output, output_lines = _stdout_expectation(public, block)
                if output_lines and interactive is not None and not _is_print(final.value):
                    final.value = ast.Call(func=ast.Name(id="_v5_display", ctx=ast.Load()), args=[final.value], keywords=[])
                    code = ast.unparse(tree)
                if output_lines:
                    lines.extend(output_lines)
        if error or assertion_lines or output is not None:
            plans.append(Example(code, (min(lines), max(lines)), error, bool(assertion_lines or output is not None), output, assertion_lines))
    if len(plans) == 1:
        return plans[0]
    return None


_RUN_PROBE = """\
import contextlib
import io
import json

def _v5_matches(actual, kind, expected):
    if kind == "type":
        return type(actual) is getattr(__import__("builtins"), expected)
    if type(expected) not in {int, float}:
        if type(actual) is not type(expected):
            return False
    elif isinstance(actual, bool):
        return False
    return bool(actual == expected)

def _v5_mismatch(actual, kind, expected):
    observed = type(actual).__name__ if kind == "type" else repr(actual)[:110]
    return f"Expected {kind} {expected!r}, observed {observed}"

def _v5_display(value):
    if value is not None:
        print(repr(value))

with contextlib.redirect_stdout(io.StringIO()) as _v5_capture:
    try:
        exec(compile(_v5_source, "<public issue>", "exec", optimize=0), {"__name__": "__main__", "_v5_matches": _v5_matches, "_v5_display": _v5_display, "_v5_mismatch": _v5_mismatch})
    except Exception as _v5_error:
        _v5_tb = _v5_error.__traceback__
        while _v5_tb.tb_next is not None:
            _v5_tb = _v5_tb.tb_next
        _v5_name = type(_v5_error).__name__
        _v5_message = str(_v5_error)
        _v5_detail = _v5_name + (": " + _v5_message if _v5_message else "")
        if type(_v5_error).__module__ != "builtins" and _v5_expected_error.startswith(type(_v5_error).__module__ + "."):
            _v5_detail = type(_v5_error).__module__ + "." + _v5_detail
        if _v5_expected_error in {_v5_detail, _v5_detail.partition(": ")[0]}:
            _v5_status = "reported_error"
        elif _v5_name == "AssertionError" and _v5_tb.tb_frame.f_code.co_filename == "<public issue>" and _v5_tb.tb_lineno in _v5_assert_lines:
            _v5_status = "assertion_failed"
        else:
            _v5_status = "other_error"
    else:
        _v5_detail = ""
        _v5_status = "completed"
        if _v5_expected_output is not None and _v5_capture.getvalue() != _v5_expected_output:
            _v5_status = "assertion_failed"
            _v5_detail = "Expected stdout: " + repr(_v5_expected_output[:95]) + "; observed: " + repr(_v5_capture.getvalue()[:95])
print(_v5_marker + json.dumps({"status": _v5_status, "detail": _v5_detail[:240]}))
"""


def run_example(plan: Example, env, python: str, timeout: float) -> dict:
    from minisweagent.environments.docker import DockerEnvironment

    allowed = {
        "--rm", "--network=none", "--cap-drop=ALL", "--security-opt=no-new-privileges", "--init",
        "--read-only",
    }
    allowed_prefixes = ("--platform=", "--memory=", "--cpus=", "--pids-limit=", "--user=")
    if (
        not isinstance(env, DockerEnvironment)
        or env.config.run_args.count("--network=none") != 1
        or env.config.forward_env
        or any(arg not in allowed and not arg.startswith(allowed_prefixes) for arg in env.config.run_args)
    ):
        raise ValueError("An unmounted offline Docker environment is required")
    if timeout <= 0:
        raise ValueError("A positive timeout is required")
    marker = "EXAMPLE_DONE_" + uuid.uuid4().hex
    header = (
        f"_v5_marker = {marker!r}\n"
        f"_v5_source = {plan.code!r}\n"
        f"_v5_expected_error = {plan.error!r}\n"
        f"_v5_expected_output = {plan.output!r}\n"
        f"_v5_assert_lines = {plan.assertion_lines!r}\n"
    )
    command = shlex.join(["timeout", "--kill-after=1s", f"{timeout}s", python, "-c", header + _RUN_PROBE])
    try:
        result = env.execute({"command": command}, timeout=timeout + 2)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"status": "unavailable", "detail": type(exc).__name__}
    output = result.get("output", "").splitlines()
    last = output[-1] if output else ""
    if result.get("returncode") == 0 and last.startswith(marker):
        try:
            verdict = json.loads(last.removeprefix(marker))
        except json.JSONDecodeError:
            verdict = None
        if isinstance(verdict, dict) and verdict.get("status") in {
            "completed", "reported_error", "assertion_failed", "other_error"
        }:
            return {**verdict, "result": result}
    return {"status": "unavailable", "detail": last[:240], "result": result}


def compare_example(plan: Example, before: dict, after: dict) -> dict:
    a, b = before["status"], after["status"]
    reproduced = a in {"reported_error", "assertion_failed"}
    status = "inconclusive"
    if reproduced:
        if b == "completed":
            status = "verified" if plan.assertion else "error_cleared"
        elif b in {"reported_error", "assertion_failed"}:
            status = "still_failing"
        elif b == "other_error":
            status = "changed_error"
    return {
        "kind": "public_python", "status": status, "evidence_lines": list(plan.lines),
        "before": a, "after": b, "baseline_reproduced": reproduced,
        "after_no_crash": b in {"completed", "assertion_failed"},
        "after_assertions_passed": b == "completed" if plan.assertion else None,
        "reason": f"Public example L{plan.lines[0]}-{plan.lines[1]}: {a} -> {b}. "
        + (after.get("detail") or ("No value assertion." if not plan.assertion else "")),
    }
