"""Read only tracked blobs from the pinned revision, edit an in-memory copy."""
import ast
import difflib
import hashlib
import io
import json
import os
import re
import subprocess
from pathlib import Path


def is_test(path):
    return bool(re.search(r"(^|/)(tests?/|test_.*\.py$|.*_test\.py$|conftest\.py$)", path))


def git(repo, *args, data=None):
    return subprocess.run(["git", "-C", str(repo), *args], input=data, capture_output=True,
                          check=True, timeout=45).stdout


def load_task(data, name):
    if not re.fullmatch(r"[\w.-]+__[\w.-]+-\d+", name):
        raise ValueError("Bad instance id")
    root = Path(data) / name
    raw = json.loads((root / "task.json").read_text(encoding="utf-8-sig"))
    task = {key: raw[key] for key in ("instance_id", "problem_statement", "base_commit", "repo")}
    rev = task["base_commit"]
    if task["instance_id"] != name or not re.fullmatch("[0-9a-f]{40}", rev):
        raise ValueError("Invalid task identity")
    repo = root / "repo"
    task["tree"] = git(repo, "rev-parse", rev + "^{tree}").decode().strip()
    image_tag = os.environ.get("A7_IMAGE_TAG", "latest").strip() or "latest"
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", image_tag):
        raise ValueError("Invalid A7_IMAGE_TAG")
    task["image"] = "swebench/sweb.eval.x86_64." + name.lower().replace("__", "_1776_") + ":" + image_tag
    files = {}
    blobs = []
    for record in git(repo, "ls-tree", "-rz", "-l", rev).split(b"\x00"):
        if not record:
            continue
        meta, path = record.split(b"\t", 1)
        mode, kind, sha, size = meta.split()
        path = path.decode("utf-8", "replace")
        if (mode in (b"100644", b"100755")
                and (path.endswith((".py", ".rst", ".md", ".toml"))
                     or (path.endswith((".cfg", ".ini")) and int(size) <= 131_072))
                and int(size) <= 1_500_000 and re.fullmatch(r"[\w./-]+", path)):
            blobs.append((path, sha))
    if not blobs:
        raise ValueError("No readable files")
    src = io.BytesIO(git(repo, "cat-file", "--batch", data=b"".join(s + b"\n" for _, s in blobs)))
    for path, sha in blobs:
        actual, kind, length = src.readline().split()
        if actual != sha or kind != b"blob":
            raise ValueError("Incorrect Git blob")
        body = src.read(int(length))
        src.read(1)
        try:
            files[path] = body.decode("utf-8")
        except UnicodeDecodeError:
            continue
    return task, files


def digest(patch):
    return hashlib.sha256(patch.encode()).hexdigest()


class Workspace:
    def __init__(self, files, validate_edit=False, recover_edit=False):
        self.base = files
        self.files = files.copy()
        self.history = {"base": {}}
        self.active = "base"
        self.validate_edit = validate_edit
        self.recover_edit = recover_edit

    def diff(self, snapshot=None):
        lines = []
        changes = self.history[self.active if snapshot is None else snapshot]
        for path in sorted(changes):
            for s in difflib.unified_diff(self.base[path].splitlines(True), changes[path].splitlines(True),
                                          "a/" + path, "b/" + path):
                lines.append(s if s.endswith("\n") else s + "\n\\ No newline at end of file\n")
        return "".join(lines)

    def edit(self, path, old, new):
        if path not in self.base or not path.endswith(".py") or is_test(path):
            raise ValueError("Edit an existing production .py file only")
        text = self.files[path]
        if not old.strip() or old == new:
            raise ValueError("old must match exactly once, and new must differ")
        if text.count(old) != 1:
            if self.recover_edit:
                from .patch.validator import recover as recover_edit_fn
                recovered = recover_edit_fn(text, old, new)
                if recovered is not None:
                    old, new = recovered
            if text.count(old) != 1:
                raise ValueError("old must match exactly once, and new must differ")
        changed = text.replace(old, new, 1)
        if not changed.strip() or "\x00" in changed:
            raise ValueError("Empty or binary file")
        if self.validate_edit:
            from .patch.validator import validate as validate_edit_fn
            validate_edit_fn(text, old, new)
        else:
            try:
                ast.parse(changed)
            except SyntaxError as exc:
                raise ValueError(f"Rejected syntax at line {exc.lineno}: {exc.msg}") from None
        edits = dict(self.history[self.active])
        if changed != self.base[path]:
            edits[path] = changed
        else:
            edits.pop(path, None)
        prev = self.active
        self.active = "v" + str(len(self.history))
        self.history[self.active] = edits
        self.files[path] = changed
        if len(self.diff().encode()) > 50000:
            self.history.pop(self.active)
            self.restore(prev)
            raise ValueError("Patch exceeds 50 KB")
        return self.active

    def restore(self, snapshot):
        if snapshot not in self.history:
            raise ValueError("Unknown snapshot")
        self.active = snapshot
        self.files = self.base | self.history[snapshot]

    def read(self, path, start, count):
        if path not in self.files:
            raise ValueError("Unknown path. Search for the file first.")
        start = max(1, int(start))
        lines = self.files[path].splitlines()
        return "\n".join(f"{n}: {line}" for n, line in enumerate(
            lines[start-1:start-1+min(120, max(1, int(count)))], start))
