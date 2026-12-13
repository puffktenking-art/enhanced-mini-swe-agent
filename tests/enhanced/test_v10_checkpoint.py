"""Offline integration tests using only synthetic Git repositories."""

import ast
import shutil
import subprocess
from pathlib import Path

import pytest

from minisweagent.enhanced.v10.checkpoint import _CHECK, capture, inspect_candidate, validate_submission
from minisweagent.environments.local import LocalEnvironment

_FORBIDDEN = [
    "tests/check.py",
    "pkg/testCase.py",
    "pkg/test_core.py",
    "pkg/core_test.py",
    "benchmarks/speed.py",
    "pkg/benchmark.py",
    "pkg/settings.py",
    "pkg/config.py",
    "setup.py",
    "docs/guide.py",
    "pkg/odd name.py",
    "pkg/.hidden.py",
    "readme.md",
]


def git(root: Path, *args: str, data: bytes = b"") -> bytes:
    return subprocess.run(["git", *args], cwd=root, input=data, capture_output=True, check=True).stdout


@pytest.fixture(scope="session")
def seed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("checkpoint-seed")
    git(root, "init", "-q")
    git(root, "config", "core.autocrlf", "false")
    git(root, "config", "core.filemode", "false")
    git(root, "symbolic-ref", "HEAD", "refs/heads/main")
    stream = b"commit refs/heads/main\ncommitter Fixture <local@example.invalid> 1234567890 +0000\ndata 4\nbase\n"
    files = dict.fromkeys(["pkg/core.py", "pkg/__init__.py", *_FORBIDDEN], b"x = 1\n")
    files.update(
        {
            "src/Library/__init__.py": b"",
            "src/Library/tools.py": b"def compute():\n    return 1\n",
            "src/Library/config.py": b"class Options:\n    value = 1\n",
            "src/Library/settings.py": b"DEFAULT = 1\n",
            "standalone/tools.py": b"def helper():\n    return 1\n",
            "config.py": b"class Defaults:\n    value = 1\n",
            "tests/__init__.py": b"",
            "tests/tools.py": b"def helper():\n    return 1\n",
            "benchmarks/__init__.py": b"",
            "benchmarks/config.py": b"class Options:\n    value = 1\n",
        }
    )
    for name, content in files.items():
        stream += f"M 100644 inline {name}\ndata {len(content)}\n".encode() + content + b"\n"
    git(root, "fast-import", "--quiet", data=stream + b"\ndone\n")
    git(root, "read-tree", "HEAD")
    git(root, "checkout-index", "--all")
    return root


@pytest.fixture
def repo(seed: Path, tmp_path: Path) -> Path:
    return shutil.copytree(seed, tmp_path / "fixture with spaces")


def write(repo: Path, name: str, text: str) -> None:
    (repo / name).write_text(text, encoding="utf-8", newline="\n")


def stage(repo: Path, name: str) -> None:
    oid = git(repo, "hash-object", "-w", name).strip()
    git(repo, "update-index", "--index-info", data=b"100644 " + oid + b"\t" + name.encode() + b"\n")


def test_staged_unstaged_and_untracked_are_isolated(repo: Path):
    env = LocalEnvironment(cwd=str(repo))
    head = git(repo, "rev-parse", "HEAD").decode().strip()
    write(repo, "reproduce.py", "not valid python :")
    assert inspect_candidate(env, expected_head=head) == ("clean", "")
    write(repo, "pkg/core.py", "x = 2\n")
    stage(repo, "pkg/core.py")
    write(repo, "pkg/__init__.py", "from pathlib import Path\nPath('executed').touch()\ntext = '\u03bb'\n")
    original_index = (repo / ".git/index").read_bytes()
    objects = git(repo, "count-objects", "-v")
    patch = git(repo, "diff", "HEAD").decode()
    assert patch.endswith("\n")
    assert inspect_candidate(env, expected_head=head) == ("valid", patch)
    assert validate_submission(env, patch, expected_head=head)
    assert git(repo, "count-objects", "-v") == objects
    assert (repo / ".git/index").read_bytes() == original_index
    assert not (repo / "executed").exists()
    assert not list((repo / "pkg").glob("**/*.pyc"))


def test_valid_explicit_patch_survives_broken_edit_and_revert(repo: Path):
    env = LocalEnvironment(cwd=str(repo))
    write(repo, "pkg/core.py", "x = 2")
    patch = capture(env)
    assert patch and patch.endswith("\n")
    write(repo, "pkg/core.py", "return 2\n")
    assert inspect_candidate(env) == ("invalid", "")
    assert capture(env) == ""
    assert not validate_submission(env, git(repo, "diff", "HEAD").decode())
    assert validate_submission(env, patch)
    write(repo, "pkg/core.py", "x = 1\n")
    assert inspect_candidate(env) == ("clean", "")
    assert validate_submission(env, patch)


@pytest.mark.parametrize(
    ("name", "production"),
    [(name, "x = 2\n") for name in _FORBIDDEN] + [("pkg/settings.py", "return 2\n")],
)
def test_mixed_patch_rejected_as_a_whole(repo: Path, name: str, production: str):
    env = LocalEnvironment(cwd=str(repo))
    write(repo, "pkg/core.py", production)
    write(repo, name, "x = 3\n")
    assert inspect_candidate(env) == ("unsafe", "")
    assert not validate_submission(env, git(repo, "diff", "HEAD").decode())


@pytest.mark.parametrize(
    ("change", "evidence"),
    [
        ("add", "new file mode"),
        ("delete", "deleted file mode"),
        ("rename", "rename from"),
        ("mode", "old mode"),
        ("binary", "Binary files"),
    ],
)
def test_non_text_modifications_rejected(repo: Path, change: str, evidence: str):
    env = LocalEnvironment(cwd=str(repo))
    source = repo / "pkg/core.py"
    if change in {"add", "rename"}:
        write(repo, "pkg/other.py", "x = 1\n")
        stage(repo, "pkg/other.py")
    if change in {"delete", "rename"}:
        source.unlink()
    if change == "mode":
        git(repo, "update-index", "--chmod=+x", "pkg/core.py")
    if change == "binary":
        source.write_bytes(b"value = '\x00'\n")
    patch = git(repo, "diff", "--find-renames", "HEAD").decode()
    assert evidence in patch
    assert inspect_candidate(env) == ("unsafe", "")
    assert not validate_submission(env, patch)


def test_head_and_patch_guards(repo: Path):
    env = LocalEnvironment(cwd=str(repo))
    write(repo, "pkg/core.py", "x = 2\n")
    patch = capture(env)
    assert patch
    for head in ["0" * 40, "f" * 64, "A" * 40, "0" * 39, "HEAD;echo ignored"]:
        assert inspect_candidate(env, expected_head=head) == ("unsafe", "")
        assert not validate_submission(env, patch, expected_head=head)
    for bad in ("", "hello", patch[:-1], patch.replace("-x = 1", "-x = 9"), patch.replace("pkg/", "../")):
        assert not validate_submission(env, bad)


@pytest.mark.parametrize(
    ("name", "updated"),
    [
        ("src/Library/tools.py", "def compute():\n    return 2\n"),
        ("src/Library/config.py", "class Options:\n    value = 2\n"),
    ],
)
def test_package_module_with_original_definitions(repo: Path, name: str, updated: str):
    env = LocalEnvironment(cwd=str(repo))
    write(repo, name, updated)
    patch = git(repo, "diff", "HEAD").decode()
    assert inspect_candidate(env) == ("valid", patch)
    assert validate_submission(env, patch)
    write(repo, "src/Library/settings.py", "DEFAULT = 2\n")
    assert inspect_candidate(env) == ("unsafe", "")
    assert not validate_submission(env, git(repo, "diff", "HEAD").decode())


@pytest.mark.parametrize(
    ("name", "untracked_init"),
    [
        ("config.py", False),
        ("standalone/tools.py", True),
        ("pkg/config.py", False),
        ("src/Library/settings.py", False),
        ("tests/tools.py", False),
        ("benchmarks/config.py", False),
    ],
)
def test_candidate_cannot_make_a_restricted_module_eligible(repo: Path, name: str, untracked_init: bool):
    env = LocalEnvironment(cwd=str(repo))
    if untracked_init:
        write(repo, "standalone/__init__.py", "")
    write(repo, name, "def added_by_candidate():\n    return 2\n")
    assert inspect_candidate(env) == ("unsafe", "")
    assert not validate_submission(env, git(repo, "diff", "HEAD").decode())


def test_target_script_parses_on_python_36():
    ast.parse(_CHECK, feature_version=(3, 6))
