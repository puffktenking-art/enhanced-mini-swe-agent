"""Narrowly separate verified test-only file changes from an explicit submission."""

import os
import re
import shlex
import subprocess
import sys

from minisweagent import Environment
from minisweagent.enhanced.v10.checkpoint import validate_submission
from minisweagent.environments.docker import DockerEnvironment
from minisweagent.environments.local import LocalEnvironment

_REJECTED = ("rejected", "")
_HEADER = re.compile(
    r"diff --git a/((?:[A-Za-z0-9_][A-Za-z0-9_-]*/)*[A-Za-z0-9_][A-Za-z0-9_-]*\.py) b/\1\n"
    r"(?:index [0-9a-f]{4,64}\.\.[0-9a-f]{4,64} (?:100644|100755)\n)?"
    r"--- a/\1\n\+\+\+ b/\1\n"
)
_HUNK = re.compile(r"@@ -[0-9]{1,9}(?:,([0-9]{1,9}))? \+[0-9]{1,9}(?:,([0-9]{1,9}))? @@(?: .*)?")


def _complete(body: str) -> bool:
    """Reject dangling lines and truncated hunks even when Git tolerates trailing text."""
    lines = body.split("\n")
    if lines.pop() or not lines:
        return False
    i = 0
    while i < len(lines):
        header = _HUNK.fullmatch(lines[i])
        if not header:
            return False
        old, new = (int(count or 1) for count in header.groups())
        i += 1
        changed = False
        while old or new:
            if i >= len(lines) or not lines[i] or lines[i][0] not in " +-":
                return False
            sign = lines[i][0]
            old -= sign != "+"
            new -= sign != "-"
            if min(old, new) < 0:
                return False
            changed |= sign != " "
            i += 1
            if i < len(lines) and lines[i] == r"\ No newline at end of file":
                i += 1
        if not changed:
            return False
    return True


def _split(patch: str) -> tuple[str, str]:
    source, tests, seen = [], [], set()
    for block in re.split(r"(?m)(?=^diff --git )", patch):
        if not block:
            continue
        header = _HEADER.match(block)
        if not header or not _complete(block[header.end() :]):
            return "", ""
        path = header[1]
        if path.lower() in seen:
            return "", ""
        seen.add(path.lower())
        *parents, name = path.split("/")
        is_test = {"tests", "test"}.intersection(parents) or name.startswith("test_") or name.endswith("_test.py")
        (tests if is_test else source).append(block)
    return "".join(source), "".join(tests)


# Only the blocks to be dropped reach this script. Use a clean, disposable index
# so an untracked test or an edit that only applies to the working tree cannot pass.
_TEST_CHECK = r"""
import os, re, subprocess, sys, tempfile
from pathlib import Path

def git(*args, data=None):
    result = subprocess.run(
        ["git", "-c", "core.hooksPath=" + tmp, "-c", "core.fsmonitor=false"] + list(args),
        input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    if result.returncode:
        sys.exit(1)
    return result.stdout

with tempfile.TemporaryDirectory() as tmp:
    os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"
    os.environ["GIT_INDEX_FILE"] = str(Path(tmp) / "index")
    head = sys.argv[1]
    if git("rev-parse", "--verify", "HEAD^{commit}").strip() != head.encode("ascii"):
        sys.exit(1)
    patch = sys.stdin.buffer.read()
    entries = re.findall(
        rb"^diff --git a/(\S+) b/\1\n(?:index ([0-9a-f]+)\.\.[0-9a-f]+ ([0-9]+)\n)?", patch, re.M
    )
    if not entries or len(entries) != len(re.findall(rb"^diff --git ", patch, re.M)):
        sys.exit(1)
    for path, old, mode in entries:
        entry = git("ls-tree", "-z", head, "--", path.decode("ascii"))
        if not entry.startswith((b"100644 blob ", b"100755 blob ")):
            sys.exit(1)
        meta, name = entry.split(b"\t", 1)
        original_mode, _, oid = meta.split()
        if name != path + b"\0" or (old and (not oid.startswith(old) or original_mode != mode)):
            sys.exit(1)
    git("read-tree", head)
    git("apply", "--cached", "--check", "--whitespace=nowarn", "-", data=patch)
    print("verified")
"""


def _verified_tests(env: Environment, patch: str, head: str) -> bool:
    python = sys.executable if isinstance(env, LocalEnvironment) else "python"
    argv = [python, "-I", "-B", "-S", "-c", _TEST_CHECK, head]
    if isinstance(env, LocalEnvironment):
        cwd = env.config.cwd or None
    elif isinstance(env, DockerEnvironment) and env.container_id:
        cwd = None
        argv = [
            env.config.executable,
            "exec",
            "-i",
            "-w",
            env.config.cwd,
            *("--env=" + key for key in env.config.env),
            env.container_id,
            *env.config.interpreter,
            shlex.join(argv),
        ]
    else:
        return False
    try:
        result = subprocess.run(
            argv,
            cwd=cwd,
            env=os.environ | env.config.env,
            input=patch.encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return False
    return result.returncode == 0 and result.stdout.strip() == b"verified"


def source_only(env: Environment, patch: str, *, expected_head: str) -> tuple[str, str]:
    """Keep a verified submission intact or drop only independent, tracked test edits."""
    if not isinstance(expected_head, str) or not re.fullmatch("[0-9a-f]{40}(?:[0-9a-f]{24})?", expected_head):
        return _REJECTED
    if not isinstance(patch, str) or not patch or "\0" in patch:
        return _REJECTED
    verified = validate_submission(env, patch, expected_head=expected_head)
    source, tests = _split(patch)
    if not source:
        return _REJECTED
    if verified:
        return ("unchanged", patch) if not tests else _REJECTED
    if (
        tests
        and _verified_tests(env, tests, expected_head)
        and validate_submission(env, source, expected_head=expected_head)
    ):
        return "source_only", source
    return _REJECTED
