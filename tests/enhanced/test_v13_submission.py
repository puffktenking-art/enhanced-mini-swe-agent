# ruff: noqa: PT006 -- parameter names follow AGENTS.md.
import ast
import subprocess
from pathlib import Path

import pytest

from minisweagent.enhanced.v13.submission import _SNAPSHOT, preflight
from minisweagent.environments.local import LocalEnvironment

REJECTED = ("rejected", "")


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True).stdout.decode()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "A checkout"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "core.autocrlf", "false")
    git(root, "config", "core.hooksPath", ".git/no-hooks")
    for name in ("lib/alpha.py", "lib/beta.py", "tests/test_alpha.py", "setup.py", "pyproject.toml"):
        path = root / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"value = 1\n")
    git(root, "add", ".")
    git(root, "-c", "user.name=Tester", "-c", "user.email=test@example.invalid", "commit", "-qm", "initial")
    return root


def submit(root: Path, explicit: str | None = None) -> tuple[str, str]:
    return preflight(
        LocalEnvironment(cwd=str(root)), expected_head=git(root, "rev-parse", "HEAD").strip(), explicit=explicit
    )


def diff(root: Path, *paths: str) -> str:
    return git(root, "diff", "--no-color", "--no-textconv", "--no-ext-diff", "HEAD", "--", *paths)


def test_capture_includes_staged_and_worktree_edits_without_executing_source_or_changing_index(repo: Path):
    assert submit(repo) == ("empty", "")
    (repo / "lib/alpha.py").write_bytes(b"value = 2\n")
    git(repo, "add", "lib/alpha.py")
    (repo / "lib/beta.py").write_bytes(b"from pathlib import Path\r\nPath('ran').touch()\r\n# \xc3\xa9\r\n")
    (repo / "scratch.py").write_bytes(b"value = 0\n")
    original = diff(repo)
    before = (repo / ".git/index").read_bytes()
    assert "+value = 2" in original and "+# é\r\n" in original and "scratch.py" not in original
    assert submit(repo) == ("unchanged", original)
    assert not (repo / "ran").exists()
    assert (repo / ".git/index").read_bytes() == before


def test_mixed_test_edits_require_admission_and_never_change_original(repo: Path):
    (repo / "tests/test_alpha.py").write_bytes(b"value = 9\n")
    assert submit(repo) == REJECTED
    git(repo, "add", "tests/test_alpha.py")
    (repo / "lib/alpha.py").write_bytes(b"value = 2\n")
    mixed, source = diff(repo), diff(repo, "lib/alpha.py")
    assert source != mixed
    assert submit(repo) == submit(repo, mixed) == ("source_only", source)
    assert diff(repo) == mixed
    (repo / "pyproject.toml").write_bytes(b"value = 7\n")
    assert submit(repo) == REJECTED
    assert submit(repo, mixed) == ("source_only", source)


def test_explicit_empty_invalid_and_stale_text_are_never_replaced_with_live_edits(repo: Path):
    (repo / "lib/alpha.py").write_bytes(b"value = 2\n")
    earlier = diff(repo)
    (repo / "lib/alpha.py").write_bytes(b"value = 3\n")
    assert submit(repo, "") == ("empty", "")
    for broken in (earlier[:-1], "note\n" + earlier, earlier + "trailing text\n", earlier.replace("-value", "-other")):
        assert submit(repo, broken) == REJECTED
    assert submit(repo, earlier) == ("unchanged", earlier)
    assert submit(repo) == ("unchanged", diff(repo)) != ("unchanged", earlier)


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("setup.py", b"value = 3\n"),
        ("lib/beta.py", b"return 2\n"),
        ("lib/beta.py", b"binary\x00bytes\n"),
        ("lib/beta.py", b"# \xff\n"),
        ("lib/new.py", b"value = 4\n"),
    ],
)
def test_forbidden_tracked_changes_reject_entire_draft(repo: Path, name: str, data: bytes):
    (repo / "lib/alpha.py").write_bytes(b"value = 2\n")
    (repo / name).write_bytes(data)
    git(repo, "add", name)
    assert submit(repo) == REJECTED
    assert submit(repo, diff(repo, "lib/alpha.py")) == ("unchanged", diff(repo, "lib/alpha.py"))


def test_mismatched_head_and_nonroot_cannot_submit_even_with_well_formed_edits(repo: Path):
    (repo / "lib/alpha.py").write_bytes(b"value = 2\n")
    env = LocalEnvironment(cwd=str(repo))
    for head in ("", "HEAD", "0" * 40):
        for explicit in (None, "", diff(repo)):
            assert preflight(env, expected_head=head, explicit=explicit) == REJECTED
    assert submit(repo / "lib") == REJECTED
    ast.parse(_SNAPSHOT, feature_version=(3, 6))
