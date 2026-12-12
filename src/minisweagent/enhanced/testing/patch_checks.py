"""Check changed Python source without importing it."""

from __future__ import annotations

import ast
import json
import shlex
import subprocess
import time
from collections import Counter
from pathlib import Path

_READ_AND_COMPILE = r"""
import io
import json
import subprocess
import sys
import tokenize
from pathlib import Path

commit = sys.argv[1]
root = Path.cwd().resolve()
diff = subprocess.check_output([
    "git", "diff", "--name-only", "-z", "--diff-filter=ACMRT", commit, "--", "*.py"
])
rows = []
skipped = []
for name in filter(None, diff.decode("utf-8", "surrogateescape").split("\0")):
    path = root / name
    if len(rows) >= 8 or path.resolve() != path or not path.is_file() or path.stat().st_size > 262144:
        skipped.append(name)
        continue
    content = path.read_bytes()
    syntax = None
    try:
        compile(content, name, "exec", dont_inherit=True)
    except (SyntaxError, ValueError) as error:
        syntax = {"line": getattr(error, "lineno", None) or 1, "message": str(error).splitlines()[0]}
    row = {"path": name, "syntax": syntax}
    if syntax is None:
        old = subprocess.run(["git", "show", commit + ":" + name], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        texts = {}
        for key, data in (("after", content), ("before", old.stdout)):
            try:
                encoding = tokenize.detect_encoding(io.BytesIO(data).readline)[0]
                texts[key] = data.decode(encoding)
            except (UnicodeError, SyntaxError, LookupError):
                break
        row.update(texts)
    rows.append(row)
print(json.dumps({"files": rows, "skipped": skipped}))
"""


def unreachable(source: str) -> list[dict]:
    """Flag statements following an unconditional transfer in the same suite."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    result = []
    for node in ast.walk(tree):
        for _, value in ast.iter_fields(node):
            if isinstance(value, list):
                for first, second in zip(value, value[1:]):
                    if isinstance(first, (ast.Return, ast.Raise, ast.Break, ast.Continue)) and isinstance(
                        second, ast.stmt
                    ):
                        result.append(
                            {
                                "code": "unreachable",
                                "line": second.lineno,
                                "message": f"Unreachable statement after {type(first).__name__.lower()} on line {first.lineno}",
                            }
                        )
    return result


def _ruff(source: str, name: str, executable: Path, deadline: float) -> list[dict]:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Static check budget exhausted")
    result = subprocess.run(
        [
            str(executable),
            "check",
            "--isolated",
            "--no-cache",
            "--select",
            "F821",
            "--output-format",
            "json",
            "--stdin-filename",
            name,
            "-",
        ],
        input=source,
        text=True,
        capture_output=True,
        timeout=remaining,
    )
    if result.returncode not in {0, 1}:
        raise ValueError("Ruff check failed: " + result.stderr[:200])
    return [
        {"code": item["code"], "line": item["location"]["row"], "message": item["message"]}
        for item in json.loads(result.stdout)
        if item["code"] == "F821"
    ]


def _new_findings(before: str, after: str, old: list[dict], new: list[dict]) -> list[dict]:
    def keys(source: str, findings: list[dict]):
        lines = source.splitlines()
        for item in findings:
            message = item["message"].partition(" on line ")[0] if item["code"] == "unreachable" else item["message"]
            yield item["code"], message, lines[item["line"] - 1].strip()

    existing = Counter(keys(before, old))
    result = []
    for key, item in zip(keys(after, new), new, strict=True):
        if existing[key]:
            existing[key] -= 1
        else:
            result.append(item)
    return result


def check_changed_python(env, commit: str, ruff: Path, seconds: int) -> dict:
    started = time.monotonic()
    command = shlex.join(["python", "-I", "-c", _READ_AND_COMPILE, commit])
    findings = []
    result = {"status": "unavailable", "findings": findings, "checked": 0, "ruff_checked": 0, "skipped": []}
    try:
        output = env.execute({"command": command}, timeout=seconds)
        if output["returncode"] != 0:
            raise ValueError(str(output.get("exception_info") or output["output"])[:200])
        payload = json.loads(output["output"])
    except (OSError, TimeoutError, subprocess.TimeoutExpired, ValueError) as error:
        return result | {"reason": str(error), "seconds": round(time.monotonic() - started, 3)}
    result.update(status="clean", checked=len(payload["files"]), skipped=payload["skipped"])
    lint_errors = []
    for row in payload["files"]:
        if row["syntax"]:
            findings.append({"path": row["path"], "code": "syntax", **row["syntax"]})
            continue
        before, after = row.get("before"), row.get("after")
        if before is None or after is None:
            result["skipped"].append(row["path"])
            continue
        old, new = unreachable(before), unreachable(after)
        try:
            lint = _ruff(after, row["path"], ruff, started + seconds)
            if lint and before:
                old.extend(_ruff(before, row["path"], ruff, started + seconds))
            new.extend(lint)
            result["ruff_checked"] += 1
        except (OSError, TimeoutError, subprocess.TimeoutExpired, ValueError) as error:
            lint_errors.append(f"{row['path']}: {error}")
        findings.extend({"path": row["path"], **item} for item in _new_findings(before, after, old, new))
    if any(item["code"] == "syntax" for item in findings):
        result["status"] = "syntax_error"
    elif findings:
        result["status"] = "warnings"
    elif not payload["files"] and not payload["skipped"]:
        result["status"] = "not_applicable"
    elif result["skipped"] or lint_errors:
        result["status"] = "partial"
    if lint_errors:
        result["ruff_errors"] = lint_errors
    return result | {"seconds": round(time.monotonic() - started, 3)}
