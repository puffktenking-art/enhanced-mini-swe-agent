"""Check for a Python AST delta on a verified, source-only patch."""

import os
import re
import shlex
import subprocess
import sys

from minisweagent import Environment
from minisweagent.enhanced.v10.checkpoint import validate_submission
from minisweagent.environments.docker import DockerEnvironment
from minisweagent.environments.local import LocalEnvironment

# Use the repository's interpreter and inspect blobs from a disposable HEAD index.
# Only a fixed verdict leaves the subprocess. Neither version is imported or run.
_COMPARE = r"""
import ast, os, re, subprocess, sys, tempfile
from pathlib import Path

def git(*args, data=None):
    result = subprocess.run(
        ["git", "-c", "core.hooksPath=" + tmp, "-c", "core.fsmonitor=false"] + list(args),
        input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    if result.returncode:
        sys.exit(1)
    return result.stdout

def check_head():
    if git("rev-parse", "--verify", "HEAD^{commit}").strip() != head.encode("ascii"):
        sys.exit(1)

def syntax(oid, name):
    source = git("cat-file", "blob", oid.decode("ascii"))
    tree = compile(source, name, "exec", flags=ast.PyCF_ONLY_AST, dont_inherit=True)
    compile(tree, name, "exec", dont_inherit=True)
    return ast.dump(tree, include_attributes=False)

with tempfile.TemporaryDirectory() as tmp:
    head = sys.argv[1]
    os.environ.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1")
    check_head()
    objects = Path(os.fsdecode(git("rev-parse", "--git-path", "objects").strip())).resolve()
    (Path(tmp) / "objects").mkdir()
    os.environ.update(
        GIT_INDEX_FILE=str(Path(tmp) / "index"),
        GIT_ALTERNATE_OBJECT_DIRECTORIES=str(objects),
        GIT_OBJECT_DIRECTORY=str(Path(tmp) / "objects"),
    )
    git("read-tree", head)
    git("apply", "--cached", "--whitespace=nowarn", "-", data=sys.stdin.buffer.read())
    raw = git("diff", "--cached", "--raw", "--no-abbrev", "-z", "--no-renames",
              "--no-ext-diff", "--no-textconv", "--no-color", head, "--")
    entries = raw.rstrip(b"\0").split(b"\0")
    if not raw or len(entries) % 2:
        sys.exit(1)
    changed = False
    for meta, path in zip(entries[::2], entries[1::2]):
        match = re.fullmatch(rb":(100644|100755) \1 ([0-9a-f]+) ([0-9a-f]+) M", meta)
        if not match or not path.lower().endswith(b".py"):
            sys.exit(1)
        name = path.decode("ascii")
        # Do not short-circuit. A later file may have an unparseable original.
        if syntax(match[2], name) != syntax(match[3], name):
            changed = True
    check_head()
    if changed:
        print("changed")
"""


def semantic_change(env: Environment, patch: str, *, expected_head: str) -> bool:
    """Return True only for a valid, HEAD-bound patch changing at least one Python AST."""
    if not isinstance(expected_head, str) or not re.fullmatch("[0-9a-f]{40}(?:[0-9a-f]{24})?", expected_head):
        return False
    if not validate_submission(env, patch, expected_head=expected_head):
        return False
    python = sys.executable if isinstance(env, LocalEnvironment) else "python"
    argv = [python, "-I", "-B", "-S", "-W", "ignore", "-c", _COMPARE, expected_head]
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
    return result.returncode == 0 and result.stdout.strip() == b"changed"
