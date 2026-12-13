"""Exercise terminal recovery on real throwaway Git trees with deterministic tool actions."""

import hashlib
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from experiments.v132.recovery import RecoveryAgent
from minisweagent.environments.local import LocalEnvironment
from minisweagent.models.test_models import DeterministicModel, make_output

EDIT = "echo value=2 > values.py"
TEST = "echo assert True > test_values.py"
MIXED = EDIT + " && " + TEST
DONE = "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"


def git(root: Path, *args: str, data: bytes = b"") -> bytes:
    return subprocess.run(["git", *args], input=data, cwd=root, check=True, capture_output=True).stdout


@pytest.fixture(scope="session")
def seed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("mixed-source-seed")
    git(path, "init", "-q")
    git(path, "config", "core.autocrlf", "false")
    (path / "values.py").write_bytes(b"value=1\n")
    (path / "test_values.py").write_bytes(b"from values import value\nassert value == 2\n")
    (path / "notes.txt").write_bytes(b"original\n")
    git(path, "add", "values.py", "test_values.py", "notes.txt")
    git(path, "-c", "user.name=fixture", "-c", "user.email=dev@example.invalid", "commit", "-qm", "seed")
    return path


@pytest.fixture
def checkout(seed: Path, tmp_path: Path) -> Path:
    return shutil.copytree(seed, tmp_path / "agent work")


def forbidden(patch: str) -> bool:
    pytest.fail("An ineligible trajectory must not invoke independent verification")


def session(path: Path, *commands: str, verify: Callable[[str], bool] = forbidden, terminal: str = "") -> RecoveryAgent:
    steps = [make_output("step", [{"command": cmd}], cost=0.01) for cmd in commands]
    timed = terminal == "TimeExceeded"
    if timed:
        steps[-1]["extra"]["actions"].append({"command": 'python -c "import time; time.sleep(2.1)"'})
    elif terminal:
        steps.append({"role": "exit", "content": terminal, "extra": {"exit_status": terminal, "submission": ""}})
    return RecoveryAgent(
        DeterministicModel(outputs=steps),
        LocalEnvironment(cwd=str(path)),
        step_limit=0 if timed else len(steps),
        wall_time_limit_seconds=2 if timed else 0,
        verify_source=verify,
    )


def source(path: Path) -> str:
    return git(path, "diff", "--no-color", "HEAD", "--", "values.py").decode()


@pytest.mark.parametrize(
    ("command", "terminal"),
    [
        (MIXED, ""),
        (MIXED + " && git add values.py", ""),
        (MIXED + " && git add test_values.py", "TimeExceeded"),
        (MIXED + " && git add values.py test_values.py", ""),
        ("echo value=3 > values.py && git add values.py && " + MIXED, ""),
    ],
)
def test_mixed_recovery_validates_and_returns_exact_current_source(
    seed: Path, checkout: Path, command: str, terminal: str
):
    clean = shutil.copytree(seed, checkout.parent / "independent")
    checked = []

    def verify(patch: str) -> bool:
        checked.append(patch)
        assert patch == source(checkout) and "+value=2" in patch and "test_values" not in patch
        git(clean, "apply", "-", data=patch.encode())
        assert (clean / "test_values.py").read_bytes() == (seed / "test_values.py").read_bytes()
        cmd = [
            sys.executable,
            "-I",
            "-B",
            "-c",
            "import sys,runpy;sys.path.insert(0,'.');runpy.run_path('test_values.py')",
        ]
        return subprocess.run(cmd, cwd=clean, capture_output=True).returncode == 0

    agent = session(checkout, command, verify=verify, terminal=terminal)
    result = agent.run("values.py must expose value=2")
    assert result["exit_status"] == (terminal or "LimitsExceeded")
    assert result["submission_origin"] == "checkpoint" and result["checkpoint_route"] == "independently_tested_source"
    assert checked == [result["submission"]] == [source(checkout)]
    assert (
        agent.checkpoints["recovered"]
        and agent.checkpoints["sha256"] == hashlib.sha256(checked[0].encode()).hexdigest()
    )
    assert agent.messages[-1]["extra"] == result
    assert agent.n_calls == 1 and agent.model.current_index == 0
    assert git(checkout, "diff", "HEAD", "--", "test_values.py")


@pytest.mark.parametrize(
    ("outcome", "change"),
    [("deny", False), ("exception", False), ("truthy", False), ("allow", True)],
)
def test_failed_inconclusive_or_stale_verification_never_submits(checkout: Path, outcome: str, change: bool):
    checks = []

    def verify(patch: str) -> bool:
        checks.append(patch)
        if outcome == "exception":
            raise RuntimeError("verification unavailable")
        if change:
            (checkout / "values.py").write_bytes(b"value=4\n")
        if outcome == "truthy":
            return 1
        return outcome == "allow"

    agent = session(checkout, MIXED, verify=verify)
    result = agent.run()
    assert result["exit_status"] == "LimitsExceeded" and result["submission"] == ""
    assert not agent.checkpoints["recovered"] and "checkpoint_route" not in result
    assert len(checks) == 1 and "+value=2" in checks[0]
    assert (checks[0] != source(checkout)) == change


@pytest.mark.parametrize(
    ("first", "last"),
    [
        (TEST, ""),
        (MIXED, "echo changed > notes.txt"),
        (MIXED, "echo value=3 > scratch.py"),
        (MIXED, "echo value=3 > scratch.py && git add scratch.py"),
        (MIXED, "echo value= > values.py"),
        (MIXED, "echo value=0x1 > values.py"),
        (MIXED, "git restore -- values.py"),
        (EDIT, TEST + " && echo unrelated > notes.txt"),
    ],
)
def test_ineligible_mixed_worktree_never_uses_fallback(checkout: Path, first: str, last: str):
    agent = session(checkout, *([first, last] if last else [first]))
    result = agent.run()
    assert result["exit_status"] == "LimitsExceeded" and not result["submission"]
    assert "checkpoint_route" not in result and not agent.checkpoints["recovered"]


@pytest.mark.parametrize(
    ("last", "status"),
    [("ABSTAIN", "Submitted"), (DONE, "Submitted"), (DONE + " && echo malformed", "LimitsExceeded")],
)
def test_abstention_or_rejected_explicit_submission_stays_empty(checkout: Path, last: str, status: str):
    agent = session(checkout, MIXED, last)
    result = agent.run()
    assert result["exit_status"] == status and not result["submission"] and "checkpoint_route" not in result
    assert not agent.checkpoints["recovered"]
    if status == "LimitsExceeded":
        assert any(event.get("submission") == "rejected" for event in agent.events)


def test_format_exit_and_dirty_start_are_excluded(checkout: Path):
    agent = session(checkout, MIXED, terminal="RepeatedFormatError")
    result = agent.run()
    assert result["exit_status"] == "RepeatedFormatError" and not result["submission"]
    dirty = session(checkout, MIXED)
    assert not dirty.run()["submission"] and dirty.checkpoints["status"] == "disabled"


def test_existing_pure_source_and_explicit_paths_bypass_new_verifier(checkout: Path):
    first = session(checkout, EDIT).run()
    assert first["submission_origin"] == "checkpoint" and first["submission"] == source(checkout)
    assert "checkpoint_route" not in first
    git(checkout, "restore", "--", "values.py")
    submitted = session(checkout, MIXED, "SUBMIT").run()
    assert submitted["exit_status"] == "Submitted" and submitted["preflight"] == "source_only"
    assert submitted["submission"] == source(checkout) and "checkpoint_route" not in submitted
