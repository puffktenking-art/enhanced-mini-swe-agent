"""Validate against a temporary Git index before touching the task checkout."""

from __future__ import annotations

import fnmatch
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath


class PatchError(ValueError):
    def __init__(self, message: str, *, kind: str = "invalid_patch", path: str = "", symbols: tuple[str, ...] = ()):
        super().__init__(message)
        self.kind = kind
        self.path = path
        self.symbols = symbols


@dataclass
class PatchPolicy:
    # A repository-specific allowlist and any additional scoring paths are supplied at task setup.
    allowed: tuple[str, ...] = ("**",)
    protected: tuple[str, ...] = ("tests", "test", "testing", "test_*", "*_test.py", "conftest.py", "pytest.ini",
                                  "tox.ini", ".github", ".git*", ".env*", ".swebench", "swebench", "evaluation",
                                  "grader", "eval.sh")
    max_files: int = 12
    max_lines: int = 500
    max_bytes: int = 100_000

    def check_path(self, name: str) -> None:
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name or any(
            ord(ch) < 32 for ch in name
        ):
            raise PatchError(f"Unsafe path: {name!r}")
        parts = [part.casefold() for part in path.parts]
        if any(p.startswith(".git") for p in parts) or any(
            fnmatch.fnmatchcase(value, pattern.casefold())
            for pattern in self.protected for value in [name.casefold(), *parts]
        ):
            raise PatchError(f"Protected path: {name}")
        if not any(fnmatch.fnmatchcase(name, pattern) for pattern in self.allowed):
            raise PatchError(f"Outside editable paths: {name}")


def git_environment() -> dict:
    overrides = {"GIT_DIR", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "GIT_OBJECT_DIRECTORY",
                 "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_QUARANTINE_PATH"}
    return {k: v for k, v in os.environ.items() if k not in overrides}


def git(repo: Path, *args: str, data: bytes | None = None, env: dict | None = None, stdin=None, stdout=None) -> bytes:
    p = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "core.longpaths=true", "-c", "core.quotepath=false",
                        "-C", str(repo), *args], input=data, stdin=stdin, stdout=stdout or subprocess.PIPE,
                       stderr=subprocess.PIPE, env=env if env is not None else git_environment())
    if p.returncode:
        raise PatchError((p.stderr or p.stdout).decode("utf-8", "replace").strip() or f"git {args[0]}: {p.returncode}")
    return p.stdout or b""


def changed_paths(repo: Path, before: str, after: str) -> dict[str, str]:
    raw = git(repo, "diff", "--raw", "-z", "--no-renames", before, after, "--").split(b"\0")
    return {raw[i + 1].decode("utf-8"): raw[i].split()[-1].decode() for i in range(0, len(raw) - 1, 2)}


def validated_tree(repo: Path, revision: str, diff: str, policy: PatchPolicy, environ: dict) -> str:
    patch = diff.encode("utf-8")
    if len(patch) > policy.max_bytes or b"\0" in patch or not patch.startswith((b"diff --git ", b"--- a/", b"--- /dev/null")):
        raise PatchError("Expected a bounded UTF-8 unified diff")
    if any(line.startswith((b"GIT binary patch", b"Binary files ")) for line in patch.splitlines()):
        raise PatchError("Binary changes are outside the text patch policy")
    with tempfile.TemporaryDirectory(dir=repo / ".git") as tmp:
        env = dict(environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))
        git(repo, "read-tree", revision, env=env)
        flags = ["--cached", "--whitespace=nowarn", "-p1"]
        git(repo, "apply", "--check", *flags, "-", data=patch, env=env)
        git(repo, "apply", *flags, "-", data=patch, env=env)
        tree = git(repo, "write-tree", env=env).decode().strip()
    changes = changed_paths(repo, revision, tree)
    if not 0 < len(changes) <= policy.max_files:
        raise PatchError(f"Changed file count outside limits: {len(changes)}")
    stats = git(repo, "diff", "--no-ext-diff", "--no-textconv", "--numstat", "--no-renames", "-z", revision, tree)
    total = 0
    for row in stats.rstrip(b"\0").split(b"\0"):
        added, removed, _ = row.split(b"\t", 2)
        if not added.isdigit() or not removed.isdigit():
            raise PatchError("Expected text line counts")
        total += int(added) + int(removed)
    if total > policy.max_lines:
        raise PatchError(f"Changed line count {total} exceeds {policy.max_lines}")
    for path, status in changes.items():
        policy.check_path(path)
        for version in (revision, tree):
            # A directory-to-file transition also lists the changed leaf paths.
            record = git(repo, "--literal-pathspecs", "ls-tree", "-z", version, "--", path)
            if record and record.split(b" ", 1)[0] not in {b"100644", b"100755", b"040000"}:
                raise PatchError(f"Unsupported file mode: {path}")
        if path.endswith(".py") and status != "D":
            try:
                compile(git(repo, "cat-file", "blob", f"{tree}:{path}"), path, "exec", dont_inherit=True)
            except (SyntaxError, ValueError) as exc:
                raise PatchError(f"{type(exc).__name__}: {exc}") from exc
    return tree
