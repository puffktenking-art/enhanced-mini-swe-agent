"""Task-side worker. Only the standard library and Git are required in the container."""

from __future__ import annotations

import hashlib
import json
import re
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from ..patch.validator import PatchError, PatchPolicy, changed_paths, git, git_environment, validated_tree

BASE = "refs/a7/base"
SNAPS = "refs/a7/snapshots/"


def rev(repo: Path, ref: str) -> str:
    return git(repo, "rev-parse", "--verify", ref).decode().strip()


def clean(repo: Path) -> None:
    dirty = git(repo, "status", "--porcelain=v1", "--untracked-files=all")
    if dirty:
        raise PatchError("Task checkout differs from its snapshot:\n" + dirty.decode("utf-8", "replace"))


@contextmanager
def task_lock(repo: Path):
    # OS locks are released even if a worker process is interrupted.
    with (repo / ".git" / "a7-task.lock").open("a+b") as stream:
        try:
            import fcntl
        except ImportError:
            import msvcrt

            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def initialize(source: str, parent: str | None = None, **policy) -> dict:
    source_dir = Path(source).resolve(strict=True)
    base = rev(source_dir, "HEAD")
    parent_dir = Path(parent or tempfile.gettempdir()).resolve(strict=True)
    if parent_dir == source_dir or source_dir in parent_dir.parents:
        raise PatchError("Choose a task directory outside the source checkout")
    repo = Path(tempfile.mkdtemp(prefix="a7-task-", dir=parent_dir))
    # Copy exactly the initial commit and tree. Other branches, history, and source Git configuration stay outside.
    git(repo, "init", "-q", *(["--object-format=sha256"] if len(base) == 64 else []))
    tree = rev(source_dir, base + "^{tree}")
    objects = {base.encode(), tree.encode()}
    for entry in git(source_dir, "ls-tree", "-r", "-t", "-z", base).split(b"\0"):
        if entry:
            _, kind, oid = entry.split(b"\t", 1)[0].split()
            if kind in {b"tree", b"blob"}:
                objects.add(oid)
    with tempfile.TemporaryFile() as pack:
        git(source_dir, "pack-objects", "--stdout", data=b"\n".join(sorted(objects)) + b"\n", stdout=pack)
        pack.seek(0)
        git(repo, "index-pack", "--stdin", stdin=pack)
    (repo / ".git" / "shallow").write_bytes(base.encode() + b"\n")
    git(repo, "config", "core.autocrlf", "false")
    git(repo, "checkout", "--detach", base)
    git(repo, "update-ref", BASE, base)
    git(repo, "update-ref", SNAPS + base, base)
    clean(repo)
    (repo / ".git" / "a7-policy.json").write_text(json.dumps(policy), encoding="utf-8")
    return {"cwd": str(repo), "base_revision": base}


def known(repo: Path, target: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", target) or rev(repo, SNAPS + target) != target:
        raise PatchError(f"Unknown task snapshot: {target}")
    return target


def export_diff(repo: Path, base: str, target: str) -> str:
    if base != rev(repo, BASE):
        raise PatchError("Export requires the initial task base revision")
    return git(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--binary",
               "--src-prefix=a/", "--dst-prefix=b/", base, known(repo, target), "--").decode("utf-8")


def describe(repo: Path, target: str, status: str) -> dict:
    base = rev(repo, BASE)
    candidate = None if target == base else git(repo, "show", "-s", "--format=%s", target).decode().strip()
    diff = export_diff(repo, base, target)
    return dict(snapshot_id=target, revision=target, candidate_id=candidate, diff_hash=hashlib.sha256(diff.encode()).hexdigest(),
                restore_status=status, changes=changed_paths(repo, base, target))


def checkout(repo: Path, target: str) -> None:
    git(repo, "checkout", "--no-overwrite-ignore", "--detach", target)
    if rev(repo, "HEAD") != target:
        raise PatchError("Snapshot revision verification failed")
    clean(repo)


def operate(cwd: str, action: str, **args):
    repo = Path(cwd).resolve(strict=True)
    marker = repo / ".git" / "a7-policy.json"
    if not marker.is_file():
        raise PatchError("Expected a private task checkout created by VersionManager")
    policy = PatchPolicy(**json.loads(marker.read_text(encoding="utf-8")))
    with task_lock(repo):
        head = rev(repo, "HEAD")
        if action == "export":
            return export_diff(repo, args["base_revision"], args["snapshot_id"])
        clean(repo)
        if action == "current":
            return describe(repo, known(repo, head), "verified")
        if action == "resume":
            known(repo, head)
            return {"base_revision": rev(repo, BASE), "revision": head}
        if action == "read":
            if args["revision"] != head:
                raise PatchError("Edit context is stale")
            path = args["path"]
            policy.check_path(path)
            obj = f"{head}:{path}"
            if int(git(repo, "cat-file", "-s", obj)) > 2_000_000:
                raise PatchError("File is too large for exact-text edits")
            return git(repo, "cat-file", "blob", obj).decode("utf-8")
        if action == "restore":
            target = known(repo, args["snapshot_id"])
            checkout(repo, target)
            return dict(previous_revision=head, verified=True, snapshot=describe(repo, target, "restored"))
        if action not in {"validate", "apply"}:
            raise PatchError(f"Unknown operation: {action}")
        base, diff, cid = args["base_revision"], args["diff"], args["candidate_id"]
        if hashlib.sha256((base + "\0" + diff).encode()).hexdigest() != cid:
            raise PatchError("Candidate identity does not match its parent and diff")
        if base != head:
            if action == "apply" and head != rev(repo, BASE) and describe(repo, head, "verified")["candidate_id"] == cid:
                return describe(repo, head, "already_applied")
            raise PatchError(f"Stale candidate: parent {base}, current {head}")
        tree = validated_tree(repo, head, diff, policy, git_environment())
        if action == "validate":
            return changed_paths(repo, head, tree)
        date = git(repo, "show", "-s", "--format=%cI", head).decode().strip()
        env = git_environment()
        for role in ("AUTHOR", "COMMITTER"):
            env.update({f"GIT_{role}_NAME": "A7 task", f"GIT_{role}_EMAIL": "task@localhost", f"GIT_{role}_DATE": date})
        target = git(repo, "commit-tree", tree, "-p", head, "-m", cid, env=env).decode().strip()
        git(repo, "update-ref", SNAPS + target, target)
        checkout(repo, target)
        return describe(repo, target, "applied")


def dispatch(request: dict):
    if request["action"] == "initialize":
        return initialize(**request["args"])
    return operate(request["cwd"], request["action"], **request["args"])


def main() -> None:
    request_path = Path(sys.argv[1])
    try:
        result = dispatch(json.loads(request_path.read_bytes()))
        print(json.dumps({"value": result}, ensure_ascii=True))
    except (PatchError, OSError, UnicodeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=True))
    finally:
        request_path.unlink(missing_ok=True)
