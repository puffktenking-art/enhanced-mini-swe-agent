import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from minisweagent.enhanced.contracts import PatchCandidate
from minisweagent.enhanced.events import EventLog
from minisweagent.enhanced.patch.generator import unified
from minisweagent.enhanced.patch.validator import PatchError, PatchPolicy, git
from minisweagent.enhanced.versioning.manager import VersionManager
from minisweagent.enhanced.versioning.snapshot import operate


@pytest.fixture
def task(tmp_path):
    repo = tmp_path / "developer-checkout"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "core.autocrlf", "false")
    (repo / "pkg").mkdir()
    (repo / "pkg/a.py").write_bytes(b"answer = 1\n")
    (repo / "obsolete").write_bytes(b"old\n")
    git(repo, "add", ".")
    git(repo, "-c", "user.name=Test", "-c", "user.email=test@localhost", "commit", "-qm", "initial")
    logs = EventLog(tmp_path / "events")
    manager = VersionManager(str(repo), parent=str(tmp_path), events=logs,
                             policy=PatchPolicy(allowed=("pkg/*", "obsolete", "tests/*"), max_lines=8))
    return repo, manager


def candidate(base, diff):
    return PatchCandidate.create(base, diff, reason="fixture")


def add(path, line):
    return f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n@@ -0,0 +1 @@\n+{line}\n"


def test_cumulative_export_and_exact_rollback(task):
    repo, m = task
    root = Path(m.cwd)
    base = m.current()
    first = candidate(base.revision, unified("pkg/a.py", "answer = 1\n", "answer = 2\n") + add("pkg/new.py", "extra = 3"))
    assert m.validate(first) == {"pkg/a.py": "M", "pkg/new.py": "A"}
    assert (root / "pkg/a.py").read_bytes() == b"answer = 1\n"
    p1 = m.apply(first)
    assert m.apply(first).restore_status == "already_applied"
    delete = "diff --git a/obsolete b/obsolete\ndeleted file mode 100644\n--- a/obsolete\n+++ /dev/null\n@@ -1 +0,0 @@\n-old\n"
    p2 = m.apply(candidate(p1.revision, unified("pkg/new.py", "extra = 3\n", "extra = 9\n") + delete))
    assert p2.changes == {"pkg/a.py": "M", "pkg/new.py": "A", "obsolete": "D"} and not (root / "obsolete").exists()
    exported = m.export(base.revision, p2.snapshot_id)
    assert p2.diff_hash == hashlib.sha256(exported.encode()).hexdigest()
    assert m.restore(p1.snapshot_id).snapshot.diff_hash == p1.diff_hash
    assert (root / "pkg/new.py").read_bytes() == b"extra = 3\n" and (root / "obsolete").read_bytes() == b"old\n"
    assert VersionManager.resume(m.cwd, events=m.events).export(base.revision, p2.snapshot_id) == exported
    m.restore(base.snapshot_id)
    assert not (root / "pkg/new.py").exists() and m.export(base.revision, base.snapshot_id) == ""
    p3 = m.apply(candidate(base.revision, unified("pkg/a.py", "answer = 1\n", "answer = 8\n")))
    m.restore(p2.snapshot_id)
    assert m.current().diff_hash != p3.diff_hash and (root / "pkg/new.py").read_bytes() == b"extra = 9\n"
    assert git(repo, "status", "--porcelain") == b"" and (repo / "pkg/a.py").read_bytes() == b"answer = 1\n"
    with pytest.raises(PatchError):
        m.export(p1.revision, p2.snapshot_id)
    with pytest.raises(PatchError):
        operate(str(repo), "restore", snapshot_id=base.snapshot_id)


@pytest.mark.parametrize(("diff", "error"), [
    ("not a diff", "unified diff"),
    ("--- a/pkg/a.py\n+++ b/pkg/a.py\n@@ -1,8 +1,1 @@\n-answer = 1\n+new\n", "corrupt patch"),
    (add("../escape.py", "pass"), "path"),
    (add("tests/test_answer.py", "pass"), "Protected path"),
    (add("foreign.py", "pass"), "Outside editable paths"),
    (add("pkg/.git/config", "pass"), "path"),
    (unified("pkg/a.py", "answer = 1\n", "def broken(:\n"), "SyntaxError"),
    (unified("pkg/a.py", "answer = 1\n", "\n".join(f"x = {i}" for i in range(10)) + "\n"), "line count"),
    (add("pkg/link", "../elsewhere").replace("100644", "120000"), "file mode"),
    (unified("pkg/a.py", "answer = 99\n", "answer = 2\n"), "does not apply"),
])
def test_failed_validation_preserves_tree_and_error(task, diff, error):
    _, m = task
    with pytest.raises(PatchError, match=error):
        m.apply(candidate(m.base_revision, diff))
    assert m.current().revision == m.base_revision
    rows = [json.loads(line) for line in (m.events.directory / "events.jsonl").read_text().splitlines()]
    last = next(e for e in reversed(rows) if e["event"] == "version_error")
    assert last["operation"] == "apply" and error in last["error"]


def test_conflicting_candidates_and_external_drift(task):
    _, m = task
    a, b = [candidate(m.base_revision, unified("pkg/a.py", "answer = 1\n", f"answer = {n}\n")) for n in (2, 3)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(m.apply, item) for item in (a, b)]
    assert sum(f.exception() is None for f in futures) == 1
    assert "Stale candidate" in str(next(f.exception() for f in futures if f.exception()))
    stray = Path(m.cwd) / "untracked"
    stray.write_bytes(b"keep me")
    with pytest.raises(PatchError, match="differs from its snapshot"):
        m.restore(m.base_revision)
    assert stray.read_bytes() == b"keep me"


def test_private_checkout_excludes_future_git_objects_and_uncommitted_edits(task, tmp_path):
    original, first = task
    base = first.base_revision
    git(original, "switch", "-c", "unrelated-future")
    (original / "future.txt").write_bytes(b"future-only data")
    git(original, "add", "future.txt")
    git(original, "-c", "user.name=Test", "-c", "user.email=t@localhost", "commit", "-qm", "future")
    future = git(original, "rev-parse", "HEAD").decode().strip()
    git(original, "checkout", "--detach", base)
    (original / "pkg/a.py").write_bytes(b"uncommitted = True\n")
    other = VersionManager(str(original), parent=str(tmp_path), events=first.events)
    assert other.base_revision == base and other.read(base, "pkg/a.py") == "answer = 1\n"
    with pytest.raises(PatchError):
        git(Path(other.cwd), "cat-file", "-e", future)
    assert git(Path(other.cwd), "remote") == b"" and (original / "pkg/a.py").read_bytes() == b"uncommitted = True\n"


def test_unicode_path_with_spaces_and_no_final_newline(task):
    _, manager = task
    p1 = manager.apply(candidate(manager.base_revision, add("pkg/文字 file.py", "n = 1")))
    delta = unified("pkg/文字 file.py", "n = 1\n", "n = 2")
    p2 = manager.apply(candidate(p1.revision, delta))
    assert manager.read(p2.revision, "pkg/文字 file.py") == "n = 2"
    manager.restore(p1.snapshot_id)
    assert manager.read(p1.revision, "pkg/文字 file.py") == "n = 1\n"
