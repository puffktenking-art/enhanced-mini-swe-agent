import json
import subprocess
from hashlib import sha256
from pathlib import Path

import pytest

from bench.scripts.b_trace_checks import capture, check, classify
from minisweagent.enhanced.guidance import TRACE, Guidance
from minisweagent.enhanced.repair.adaptive import EMPTY
from minisweagent.enhanced.repair.progress import MARKER
from minisweagent.enhanced.repair.trace_v2 import Candidate, RepairPace, TraceV2Agent
from minisweagent.enhanced.repository.retrieval import RepoContext
from minisweagent.environments.local import LocalEnvironment
from minisweagent.models.test_models import DeterministicToolcallModel, make_toolcall_output


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for name in ("api.py", "test_api.py"):
        (tmp_path / name).write_bytes(b"value=0\n")
    for args in (
        ["init", "-q"],
        ["config", "core.autocrlf", "false"],
        ["add", "."],
        ["-c", "user.name=dev", "-c", "user.email=x@x", "commit", "-qm", "base"],
    ):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True)
    return tmp_path


def agent_for(repo: Path, commands: list[str]) -> TraceV2Agent:
    replies = [
        make_toolcall_output("", [{"id": str(i)}], [{"command": cmd, "tool_call_id": str(i)}])
        for i, cmd in enumerate(commands)
    ]
    return TraceV2Agent(
        DeterministicToolcallModel(outputs=replies),
        LocalEnvironment(cwd=str(repo)),
        hints=Guidance(TRACE, RepoContext("rev", [], 0, [], [], []), "", 0, 0, "low", None),
        system_template="fix",
        instance_template="{{task}}",
        step_limit=len(commands),
        cost_limit=0,
        output_path=repo / "trace.json",
        capture=capture,
        check=check,
    )


def test_no_stale_repeats_across_edits_or_missing_revision():
    pace = RepairPace()
    turns = [("cat f", "abc", 0)]
    assert not pace.observe(1, turns, EMPTY, 39)
    assert "production fix" in pace.observe(2, turns, EMPTY, 38)
    assert not pace.observe(3, turns, "a" * 64, 37) and not pace.duplicate
    assert not pace.observe(4, turns, None, 36) and not pace.duplicate
    assert "production fix" in pace.observe(10, turns, EMPTY, 30)
    assert "patch.txt" in pace.observe(36, turns, "b" * 64, 4)
    assert not pace.observe(37, [("cat patch.txt", "diff", 0)], "b" * 64, 3)


def test_duplicate_pairs_kept_in_audit_and_checkpoint_is_not_native(repo: Path):
    agent = agent_for(repo, ["cat api.py", "cat api.py", "echo value=1 > api.py", "cat api.py"])
    final = agent.run("fix")
    trace = json.loads((repo / "trace.json").read_bytes())
    assert final["exit_status"] == "LimitsExceeded"
    assert "+value=1" in final["submission"] == trace["info"]["submission"]
    assert sha256(final["submission"].encode()).hexdigest() == final["checkpoint"]
    assert [agent.messages[i]["role"] for i in sorted(agent.omit)] == ["assistant", "tool"]
    assert [m["tool_call_id"] for m in trace["messages"] if m["role"] == "tool"] == list("0123")
    assert agent.n_calls == 4


def test_preserve_explicit_submission_and_reject_stale_digest(repo: Path):
    agent = agent_for(
        repo,
        [
            "echo value=1 > api.py",
            "git diff HEAD > patch.txt",
            "cat patch.txt",
            f"echo {MARKER} && cat patch.txt",
        ],
    )
    final = agent.run("fix")
    assert final["exit_status"] == "Submitted" and "+value=1" in final["submission"]
    assert not agent.fallback and not capture(agent.env, EMPTY)
    assert check(agent.env, "", EMPTY)[0] == "unknown"


@pytest.mark.parametrize(
    "command",
    [
        "echo value=1 > test_api.py",
        "echo 'def invalid(' > api.py",
        "echo value=1 > api.py; git restore api.py",
    ],
)
def test_no_ineligible_fallback(repo: Path, command: str):
    agent = agent_for(repo, [command])
    assert not agent.run("fix")["submission"] and not agent.candidates


def test_probe_failure_and_environment_are_distinct():
    head = 'Traceback (most recent call last):\n  File "/testbed/example.py", line 1\n'
    assert classify(head + "ModuleNotFoundError: missing", 1) == "unknown"
    assert classify(head + "AssertionError: mismatch", 124) == "unknown"
    assert classify(head + "AssertionError: mismatch", 1) == "fail"
    assert classify("", 0) == "pass"
    assert Candidate("a", 4, probe="pass").rank > Candidate("b", 5).rank
