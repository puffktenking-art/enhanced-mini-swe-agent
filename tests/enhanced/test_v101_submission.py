"""Real Git diffs, isolated from any development or evaluation repositories."""

import ast
import shutil
import subprocess
from pathlib import Path

import pytest

from minisweagent.enhanced.v10.checkpoint import inspect_candidate
from minisweagent.enhanced.v101.submission import _TEST_CHECK, source_only
from minisweagent.environments.local import LocalEnvironment

_SOURCE = "lib/core.py"
_TESTS = ("tests/check.py", "lib/test/check.py", "lib/test_core.py", "lib/core_test.py")
_REJECTED = ("rejected", "")


def git(root: Path, *args: str, data: bytes = b"") -> bytes:
    return subprocess.run(["git", *args], cwd=root, input=data, check=True, capture_output=True).stdout


@pytest.fixture(scope="session")
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("submission-seed")
    git(root, "init", "-q")
    for key in ("core.autocrlf", "core.filemode", "core.symlinks"):
        git(root, "config", key, "false")
    git(root, "symbolic-ref", "HEAD", "refs/heads/main")
    stream = b"commit refs/heads/main\ncommitter Fixture <local@example.invalid> 1234567890 +0000\ndata 4\nbase\n"
    for name in [_SOURCE, "lib/extra.py", *_TESTS, "tests/link.py", "tests/data.txt", "benchmarks/run.py", "setup.py"]:
        mode = "120000" if name == "tests/link.py" else "100644"
        content = b"check.py" if mode == "120000" else b"x = 1\n"
        stream += f"M {mode} inline {name}\ndata {len(content)}\n".encode() + content + b"\n"
    git(root, "fast-import", "--quiet", data=stream + b"\ndone\n")
    git(root, "read-tree", "HEAD")
    git(root, "checkout-index", "--all")
    return root


@pytest.fixture
def repo(base: Path, tmp_path: Path) -> Path:
    return shutil.copytree(base, tmp_path / "project with spaces")


def diff(root: Path, *paths: str) -> str:
    return git(root, "diff", "--no-color", "HEAD", "--", *paths).decode()


def check(root: Path, patch: str) -> tuple[str, str]:
    head = git(root, "rev-parse", "HEAD").decode().strip()
    return source_only(LocalEnvironment(cwd=str(root)), patch, expected_head=head)


def change(root: Path, *names: str) -> None:
    for name in names:
        (root / name).write_bytes(b"x = 2\n")


def test_valid_source_kept_verbatim_even_if_worktree_has_moved_on(repo: Path):
    change(repo, _SOURCE)
    (repo / "lib/extra.py").write_bytes(b"msg = 'diff --git a/x b/y'")
    patch = diff(repo)
    (repo / _SOURCE).write_bytes(b"return 4\n")
    assert check(repo, patch) == ("unchanged", patch)


def test_only_original_test_blocks_removed_with_no_side_effects(repo: Path):
    change(repo, _SOURCE, "lib/extra.py", *_TESTS)
    (repo / _TESTS[0]).write_bytes(b"x = 4")
    patch = diff(repo)
    source = diff(repo, _SOURCE, "lib/extra.py")
    index = (repo / ".git/index").read_bytes()
    assert check(repo, patch) == ("source_only", source)
    assert inspect_candidate(LocalEnvironment(cwd=str(repo))) == ("unsafe", "")
    assert (repo / ".git/index").read_bytes() == index
    assert diff(repo) == patch


@pytest.mark.parametrize(
    ("extra", "include_source"),
    [
        ("setup.py", True),
        ("benchmarks/run.py", True),
        ("tests/data.txt", True),
        ("tests/link.py", True),
        (_TESTS[0], False),
    ],
)
def test_reject_non_test_violations_and_pure_test_changes(repo: Path, extra: str, include_source: bool):
    change(repo, _TESTS[0], extra)
    if include_source:
        change(repo, _SOURCE)
    assert check(repo, diff(repo)) == _REJECTED


@pytest.mark.parametrize(
    ("original", "altered"),
    [
        ("--- a/tests/check.py", "--- a/lib/core.py"),
        ("+++ b/tests/check.py", "+++ b/tests/other.py"),
        ("diff --git a/tests/check.py", "diff --git a/../tests/check.py"),
        ("@@ -1 +1 @@", "@@ -1,3 +1 @@"),
        ("-x = 1", "-x = 7"),
        ("tests/check.py", "tests/never_tracked.py"),
        ("100644", "100755"),
    ],
)
def test_cannot_discard_unverifiable_test_edit(repo: Path, original: str, altered: str):
    change(repo, _SOURCE, _TESTS[0])
    test = diff(repo, _TESTS[0])
    assert original in test
    (repo / "tests/never_tracked.py").write_bytes(b"x = 1\n")
    assert check(repo, diff(repo, _SOURCE) + test.replace(original, altered)) == _REJECTED


def test_reject_broken_source_duplicate_truncated_or_trailing_blocks(repo: Path):
    change(repo, _SOURCE, _TESTS[0])
    source = diff(repo, _SOURCE)
    test = diff(repo, _TESTS[0])
    for patch in (
        source.replace("+x = 2", "+return 2") + test,
        source + test + test,
        source + test[:-1],
        source + test + "not part of the diff\n",
        source + test.replace("@@ -1 +1 @@", "@@ -1 +1,2 @@"),
    ):
        assert check(repo, patch) == _REJECTED


def test_reject_changes_to_file_kind_or_head(repo: Path):
    change(repo, _SOURCE, _TESTS[0])
    patch = diff(repo)
    for head in ("", "0" * 40, "not-a-commit"):
        assert source_only(LocalEnvironment(cwd=str(repo)), patch, expected_head=head) == _REJECTED
    git(repo, "update-index", "--chmod=+x", _TESTS[0])
    assert check(repo, diff(repo)) == _REJECTED
    (repo / _TESTS[0]).unlink()
    assert check(repo, diff(repo)) == _REJECTED


def test_target_script_parses_on_python_36():
    ast.parse(_TEST_CHECK, feature_version=(3, 6))
