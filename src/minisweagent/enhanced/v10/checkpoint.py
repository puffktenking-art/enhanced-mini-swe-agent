"""Validate a source-only patch against HEAD without executing the changed code."""

import base64
import os
import re
import shlex
import subprocess
import sys

from minisweagent import Environment
from minisweagent.environments.docker import DockerEnvironment
from minisweagent.environments.local import LocalEnvironment

# Runs in the target interpreter (including Python 3.6). The disposable index and
# object directory keep validation independent of staged changes and the worktree.
_CHECK = r"""
import ast, base64, keyword, os, re, subprocess, sys, tempfile
from pathlib import Path

def git(*args, data=None):
    result = subprocess.run(
        ["git", "-c", "core.hooksPath=" + tmp, "-c", "core.fsmonitor=false"] + list(args),
        input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    if result.returncode:
        sys.exit(1)
    return result.stdout

def allowed(path, head, original):
    if not re.fullmatch(rb"(?:[a-z0-9_][a-z0-9_-]*/)*[a-z0-9_][a-z0-9_-]*\.py", path.lower()):
        return False
    excluded = {
        b"conftest", b"fixtures", b"pytest", b"unittest", b"unittests",
        b"conf", b"config", b"configs", b"configuration", b"settings", b"setup", b"noxfile",
        b"docs", b"doc", b"examples", b"example", b"samples", b"scripts", b"tools", b"ci",
    }
    package, _, name = path.rpartition(b"/")
    ambiguous = name.lower() in {b"config.py", b"tools.py"}
    parts = re.split(rb"[/_-]", (package if ambiguous else path[:-3]).lower())
    if excluded.intersection(parts) or any(part.startswith((b"test", b"bench")) for part in parts):
        return False
    if not ambiguous:
        return True

    # A candidate cannot turn a configuration file into a package module.
    parent = package.split(b"/")[-1].decode("ascii")
    if not parent.isidentifier() or keyword.iskeyword(parent):
        return False
    init = git("ls-tree", head, "--", package.decode("ascii") + "/__init__.py")
    if not init.startswith((b"100644 blob ", b"100755 blob ")):
        return False
    source = git("cat-file", "blob", original.decode("ascii"))
    tree = compile(source, path.decode("ascii"), "exec", flags=ast.PyCF_ONLY_AST, dont_inherit=True)
    return any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) for node in tree.body)

def check():
    os.environ["GIT_OPTIONAL_LOCKS"] = "0"
    os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"
    explicit = len(sys.argv) == 3
    if git("rev-parse", "--show-prefix").strip():
        sys.exit(1)
    head = git("rev-parse", "--verify", "HEAD^{commit}").strip().decode("ascii")
    if sys.argv[1] and sys.argv[1] != head:
        sys.exit(1)
    opts = ["--no-renames", "--no-ext-diff", "--no-textconv", "--no-color"]
    if explicit:
        patch = sys.stdin.buffer.read()
    else:
        patch = git("diff", *opts, "--src-prefix=a/", "--dst-prefix=b/", head, "--")
        if not patch:
            return "clean"
    if not patch.endswith(b"\n") or b"\x00" in patch or b"\n@@ " not in patch:
        sys.exit(1)
    patch.decode("utf-8")
    if re.search(rb"^(?:old mode |new mode |new file mode |deleted file mode |rename |copy |Binary files |GIT binary patch)", patch, re.M):
        sys.exit(1)

    objects = Path(os.fsdecode(git("rev-parse", "--git-path", "objects").strip())).resolve()
    os.environ["GIT_INDEX_FILE"] = str(Path(tmp) / "index")
    os.environ["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = str(objects)
    (Path(tmp) / "objects").mkdir()
    os.environ["GIT_OBJECT_DIRECTORY"] = str(Path(tmp) / "objects")
    git("read-tree", head)
    git("apply", "--cached", "--whitespace=nowarn", "-", data=patch)
    raw = git("diff", "--cached", "--raw", "--no-abbrev", "-z", *opts, head, "--")
    entries = raw.rstrip(b"\0").split(b"\0")
    if not raw or len(entries) % 2:
        sys.exit(1)
    for meta, path in zip(entries[::2], entries[1::2]):
        if not re.fullmatch(rb":(100644|100755) \1 [0-9a-f]+ [0-9a-f]+ M", meta) or not allowed(path, head, meta.split()[2]):
            sys.exit(1)
    for meta, path in zip(entries[::2], entries[1::2]):
        source = git("cat-file", "blob", meta.split()[3].decode("ascii"))
        if b"\0" in source:
            sys.exit(1)
        try:
            compile(source, path.decode("ascii"), "exec", dont_inherit=True)
        except (SyntaxError, ValueError):
            return "invalid"
    return "valid" if explicit else "valid:" + base64.b64encode(patch).decode("ascii")

with tempfile.TemporaryDirectory() as tmp:
    print(check())
"""


def _command(env: Environment, expected_head: str) -> list[str]:
    python = sys.executable if isinstance(env, LocalEnvironment) else "python"
    return [python, "-I", "-B", "-S", "-W", "ignore", "-c", _CHECK, expected_head]


def _valid_head(value: str) -> bool:
    return isinstance(value, str) and (not value or re.fullmatch("[0-9a-f]{40}(?:[0-9a-f]{24})?", value) is not None)


def inspect_candidate(env: Environment, *, expected_head: str = "") -> tuple[str, str]:
    """Return clean, valid, invalid (syntax), or unsafe, with a patch only when valid."""
    if not _valid_head(expected_head):
        return "unsafe", ""
    argv = _command(env, expected_head)
    command = argv if isinstance(env, LocalEnvironment) else shlex.join(argv)
    result = env.execute({"command": command}, timeout=15)
    if result.get("returncode") != 0:
        return "unsafe", ""
    output = result["output"].strip()
    if output in {"clean", "invalid"}:
        return output, ""
    if output.startswith("valid:") and output[6:]:
        return "valid", base64.b64decode(output[6:], validate=True).decode("utf-8")
    return "unsafe", ""


def capture(env: Environment, *, expected_head: str = "") -> str:
    """Return a validated diff of all tracked changes against HEAD, or an empty string."""
    return inspect_candidate(env, expected_head=expected_head)[1]


def validate_submission(env: Environment, patch: str, *, expected_head: str = "") -> bool:
    """Check the exact submission independently of current edits. Keep patch bytes off the command line."""
    if not isinstance(patch, str) or not patch.strip() or not _valid_head(expected_head):
        return False
    argv = [*_command(env, expected_head), "explicit"]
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
    return result.returncode == 0 and result.stdout.strip() == b"valid"
