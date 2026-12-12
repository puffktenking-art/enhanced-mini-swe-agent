"""Replay explicit public CLI expectations with a fixed diagnostic adapter."""

import json
import re
import shlex
from dataclasses import dataclass
from typing import Any

from minisweagent.enhanced.issue.models import IssueContext

_NOTE = re.compile(r"^[ \t]*#\s*([^:\s]+)\s*:")
_DIAGNOSTIC = re.compile(r"^(?:.*[/\\])?([\w.-]+\.py):(\d+):\d+: W0511: ([^:\s]+):.* \(fixme\)$")
_COMMAND = re.compile(
    r'^pylint\s+([A-Za-z_][\w.-]*\.py)\s+--notes=(["\']?)([A-Za-z0-9_?,]+)\2$', re.ASCII
)
_MARKER = "A7_PUBLIC_DIAGNOSTICS="
_SOURCE_FRAME = re.compile(r'^  File "/testbed/([^"]+)", line (\d+), in ', re.M)
_EXCEPTION = re.compile(r"^[A-Za-z_][\w.]*(?:Error|Exception): .+$")
_RUN = """
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path

filename, notes, source = json.loads(sys.argv[1])
spec = importlib.util.find_spec("pylint")
if not spec or not spec.origin or Path.cwd().resolve() not in Path(spec.origin).resolve().parents:
    raise SystemExit("Pylint must load from the checked-out repository")
with tempfile.TemporaryDirectory() as directory:
    target = Path(directory) / filename
    target.write_text(source, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-m", "pylint", "--disable=all", "--enable=fixme",
         "--output-format=text", "--msg-template={path}:{line}:{column}: {msg_id}: {msg} ({symbol})",
         "--reports=no", "--score=no", "--notes=" + notes, str(target)],
        capture_output=True, text=True, timeout=12,
    )
print("A7_PUBLIC_DIAGNOSTICS=" + json.dumps(
    {"returncode": proc.returncode, "output": proc.stdout, "stderr": proc.stderr}
))
"""


def diagnostics(output: str, filename: str) -> tuple[tuple[int, str], ...]:
    return tuple(
        sorted(
            (int(match[2]), match[3])
            for line in output.splitlines()
            if (match := _DIAGNOSTIC.fullmatch(line.strip())) and match[1] == filename
        )
    )


@dataclass(frozen=True)
class NotesProbe:
    filename: str
    notes: str
    source: str
    actual: tuple[tuple[int, str], ...]
    expected: tuple[tuple[int, str], ...]
    evidence_lines: dict[str, tuple[int, int]]


def plan_notes_probe(issue: IssueContext) -> NotesProbe | None:
    commands = [item for item in issue.evidence if item.kind == "command"]
    if len(commands) != 1 or not (command := _COMMAND.fullmatch(commands[0].text.strip())):
        return None

    filename, _, notes = command.groups()
    tags = notes.split(",")
    if len(tags) > 12 or not all(re.fullmatch(r"[A-Za-z0-9_]{1,40}|\?{1,8}", tag) for tag in tags):
        return None

    inputs = [
        block
        for block in issue.code_blocks
        if block.language.lower() in {"python", "python3", "py"}
        and len(block.code) <= 1024
        and 1 <= len(block.code.splitlines()) <= 12
        and all(not line.strip() or _NOTE.match(line) for line in block.code.splitlines())
    ]
    actual_blocks = [(item, diagnostics(item.text, filename)) for item in issue.evidence if item.kind == "actual"]
    expected_blocks = [(item, diagnostics(item.text, filename)) for item in issue.evidence if item.kind == "expected"]
    actual_blocks = [(item, rows) for item, rows in actual_blocks if rows]
    expected_blocks = [(item, rows) for item, rows in expected_blocks if rows]
    if len(inputs) != 1 or len(actual_blocks) != 1 or len(expected_blocks) != 1:
        return None
    block = inputs[0]
    observed, actual = actual_blocks[0]
    desired, expected = expected_blocks[0]
    source_tags = {
        (line_num, note[1])
        for line_num, line in enumerate(block.code.splitlines(), 1)
        if (note := _NOTE.match(line)) and note[1] in tags
    }
    if actual == expected or not set(actual + expected) <= source_tags:
        return None
    ranges = {"input": block, "command": commands[0], "actual": observed, "expected": desired}
    return NotesProbe(
        filename, notes, block.code + "\n", actual, expected,
        {key: (value.start_line, value.end_line) for key, value in ranges.items()},
    )


def execute_notes_probe(probe: NotesProbe, env: Any, python: str, timeout: float) -> dict:
    payload = json.dumps([probe.filename, probe.notes, probe.source])
    result = env.execute({"command": shlex.join([python, "-c", _RUN, payload])}, timeout=timeout)
    frame = next((line[len(_MARKER) :] for line in result["output"].splitlines() if line.startswith(_MARKER)), "")
    if result["returncode"] != 0 or result.get("exception_info") or not frame:
        return {"status": "execution_error", "reason": "Pylint probe did not complete", "execution": result}
    child = json.loads(frame)
    frames = _SOURCE_FRAME.findall(child["stderr"])
    last = child["stderr"].strip().splitlines()[-1:]
    if child["returncode"] == 1 and frames and last and _EXCEPTION.fullmatch(last[0]):
        path, line = frames[-1]
        return {"status": "crashed", "reason": f"{path}:{line}: {last[0][:180]}", **child}
    rows = diagnostics(child["output"], probe.filename)
    if child["returncode"] not in {0, 4} or (child["returncode"] == 4 and not rows) or child["stderr"].strip():
        return {"status": "execution_error", "reason": "Pylint returned an unexpected exit or diagnostic", **child}
    return {"status": "completed", "diagnostics": rows, **child}


def compare_notes(probe: NotesProbe, before: dict, after: dict) -> dict:
    def labels(rows: set[tuple[int, str]] | tuple[tuple[int, str], ...]) -> list[str]:
        return [f"line {line} `{tag}`: W0511" for line, tag in sorted(rows)]

    report: dict[str, Any] = {
        "kind": "pylint_notes",
        "before": before["status"],
        "after": after["status"],
        "baseline_reproduced": False,
        "evidence_lines": probe.evidence_lines,
        "expected_diagnostics": labels(probe.expected),
        "before_diagnostics": labels(before.get("diagnostics", ())),
        "after_diagnostics": labels(after.get("diagnostics", ())),
    }
    if before["status"] != "completed":
        return report | {"status": "not_run", "reason": "Baseline: " + before["reason"]}
    if before["diagnostics"] != probe.actual:
        return report | {"status": "inconclusive", "reason": "Baseline output differs from reported actual output"}
    report["baseline_reproduced"] = True
    if after["status"] == "crashed":
        return report | {"status": "failed", "reason": "Candidate Pylint crashed at " + after["reason"]}
    if after["status"] != "completed":
        return report | {"status": "not_run", "reason": "Candidate: " + after["reason"]}
    expected, observed = set(probe.expected), set(after["diagnostics"])
    missing, unexpected = expected - observed, observed - expected
    return report | {
        "status": "passed" if after["diagnostics"] == probe.expected else "failed",
        "missing_diagnostics": labels(missing),
        "unexpected_diagnostics": labels(unexpected),
        **({"reason": "Duplicate diagnostics"} if not missing and not unexpected and after["diagnostics"] != probe.expected else {}),
    }
