"""Exercise the V12.1 AST check against disposable, synthetic Git repositories."""

import ast
import shutil
import subprocess
from pathlib import Path

import pytest

from minisweagent.enhanced.v10.checkpoint import validate_submission
from minisweagent.enhanced.v121.semantic import _COMPARE, semantic_change
from minisweagent.environments.local import LocalEnvironment


def git(root: Path, *args: str, data: bytes = b"") -> bytes:
    return subprocess.run(["git", *args], cwd=root, input=data, check=True, capture_output=True).stdout


@pytest.fixture(scope="session")
def seed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("semantic-seed")
    git(root, "init", "-q")
    git(root, "config", "core.autocrlf", "false")
    git(root, "config", "core.filemode", "false")
    git(root, "symbolic-ref", "HEAD", "refs/heads/main")
    stream = b"commit refs/heads/main\ncommitter Fixture <local@example.invalid> 1234567890 +0000\ndata 4\nbase\n"
    files = {
        "pkg/core.py": b"def value(n):\n    return n + 1\n",
        "pkg/count.py": b"count = 1000\n",
        "pkg/side_effect.py": b"from pathlib import Path\nPath('ran-old').touch()\n",
        "pkg/z_invalid.py": b"def incomplete(:\n",
        "tests/test_core.py": b"assert True\n",
    }
    for name, raw in files.items():
        stream += f"M 100644 inline {name}\ndata {len(raw)}\n".encode() + raw + b"\n"
    git(root, "fast-import", "--quiet", data=stream + b"\ndone\n")
    git(root, "read-tree", "HEAD")
    git(root, "checkout-index", "--all")
    return root


@pytest.fixture
def repo(seed: Path, tmp_path: Path) -> Path:
    return shutil.copytree(seed, tmp_path / "repo with spaces")


def candidate(root: Path) -> tuple[LocalEnvironment, str, str]:
    head = git(root, "rev-parse", "HEAD").decode().strip()
    patch = git(root, "diff", "--no-color", "HEAD").decode()
    return LocalEnvironment(cwd=str(root)), patch, head


def git_files(root: Path) -> dict[Path, bytes]:
    return {file.relative_to(root): file.read_bytes() for file in (root / ".git").rglob("*") if file.is_file()}


@pytest.mark.parametrize(
    ("file", "updated"),
    [
        ("pkg/core.py", b"# explanation\n\ndef value(n):\n    return n + 1  # note\n"),
        ("pkg/core.py", b"\n\ndef value(n):\n    return n + 1\n\n"),
        ("pkg/core.py", b"def value(n):\n    return (n+1)"),
        ("pkg/count.py", b"count = 1_000\n"),
    ],
)
def test_unchanged_ast_rejects_otherwise_valid_patch(repo: Path, file: str, updated: bytes):
    (repo / file).write_bytes(updated)
    env, patch, head = candidate(repo)
    assert validate_submission(env, patch, expected_head=head)
    assert not semantic_change(env, patch, expected_head=head)


def test_real_change_is_checked_against_head_without_running_or_touching_the_worktree(repo: Path):
    (repo / "pkg/core.py").write_bytes(b"# note\ndef value(n):\n    return n + 1\n")
    (repo / "pkg/side_effect.py").write_bytes(b"from pathlib import Path\nPath('ran-new').touch()\n")
    env, patch, head = candidate(repo)
    (repo / "pkg/side_effect.py").write_bytes(b"invalid while reviewing :\n")
    staged = git(repo, "hash-object", "-w", "pkg/side_effect.py").strip()
    git(repo, "update-index", "--index-info", data=b"100644 " + staged + b"\tpkg/side_effect.py\n")
    (repo / "ast.py").write_bytes(b"raise RuntimeError('local module must not be imported')\n")
    before = git_files(repo)
    assert semantic_change(env, patch, expected_head=head)
    assert git_files(repo) == before
    assert (repo / "pkg/side_effect.py").read_bytes() == b"invalid while reviewing :\n"
    assert not (repo / "ran-old").exists() and not (repo / "ran-new").exists()


@pytest.mark.parametrize(
    ("extra", "replacement", "valid_patch"),
    [
        ("pkg/z_invalid.py", b"def complete():\n    return 1\n", True),
        ("pkg/count.py", b"count = \n", False),
        ("tests/test_core.py", b"assert False\n", False),
    ],
)
def test_later_invalid_or_disallowed_file_vetoes_an_earlier_change(
    repo: Path, extra: str, replacement: bytes, valid_patch: bool
):
    (repo / "pkg/core.py").write_bytes(b"def value(n):\n    return n - 1\n")
    (repo / extra).write_bytes(replacement)
    env, patch, head = candidate(repo)
    before = git_files(repo)
    assert validate_submission(env, patch, expected_head=head) is valid_patch
    assert not semantic_change(env, patch, expected_head=head)
    assert git_files(repo) == before


def test_head_binding_mode_and_patch_applicability_are_mandatory(repo: Path):
    (repo / "pkg/count.py").write_bytes(b"count = 2\n")
    env, patch, head = candidate(repo)
    assert semantic_change(env, patch, expected_head=head)
    for wrong in ("", "0" * 40, "f" * 64, "HEAD", "A" * 40):
        assert not semantic_change(env, patch, expected_head=wrong)
    assert not semantic_change(env, "", expected_head=head)
    assert not semantic_change(env, patch.replace("-count = 1000", "-count = 77"), expected_head=head)
    git(repo, "update-index", "--chmod=+x", "pkg/count.py")
    _, changed_mode, _ = candidate(repo)
    assert "new mode" in changed_mode
    assert not semantic_change(env, changed_mode, expected_head=head)


def test_target_script_parses_on_python_36():
    ast.parse(_COMPARE, feature_version=(3, 6))
