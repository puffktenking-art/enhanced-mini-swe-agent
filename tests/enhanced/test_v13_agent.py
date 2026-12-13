"""Real local checkouts verify the boundary between automatic edits and explicit submissions."""

import copy
import json
import subprocess
from pathlib import Path

import pytest

from minisweagent.enhanced.v13.agent import BudgetAgent
from minisweagent.enhanced.v13.context import TOOL_CHARS, view
from minisweagent.environments.local import LocalEnvironment
from minisweagent.models.test_models import DeterministicModel, make_output

EDIT = "echo value=2 > values.py"
DONE = "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("config", "core.autocrlf", "false")
    (tmp_path / "values.py").write_bytes(b"value=1\n")
    (tmp_path / "test_values.py").write_bytes(b"assert True\n")
    git("add", "values.py", "test_values.py")
    git("-c", "user.name=fixture", "-c", "user.email=dev@example.invalid", "commit", "-qm", "seed")
    return tmp_path


def session(path: Path, *commands: str, **kw) -> BudgetAgent:
    data = [make_output("step", [{"command": c}], cost=0.01) for c in commands]
    return BudgetAgent(
        DeterministicModel(outputs=data),
        LocalEnvironment(cwd=str(path)),
        step_limit=len(data),
        **kw,
    )


def test_short_view_preserves_calls_issue_error_and_full_original():
    messages = [
        {"role": "system", "content": "keep"},
        {"role": "user", "content": "report" * 2000},
        {"role": "assistant", "tool_calls": [{"id": "a"}]},
        {"role": "tool", "content": "start" + "a" * 20000 + "end", "tool_call_id": "a"},
        {"role": "assistant", "tool_calls": [{"id": "b"}, {"id": "c"}]},
        {"role": "tool", "content": "ok", "tool_call_id": "b"},
        {"role": "tool", "content": "start" + "c" * 20000 + "error", "tool_call_id": "c"},
    ]
    original = copy.deepcopy(messages)
    compact = view(messages)
    assert messages == original and compact[:3] == messages[:3]
    assert compact[4:6] == messages[4:6] and compact[3]["tool_call_id"] == "a"
    assert compact[3]["content"].startswith("start") and compact[3]["content"].endswith("end")
    assert len(compact[-1]["content"]) > len(compact[3]["content"])
    assert compact[-1]["content"].endswith("error") and compact[-1]["tool_call_id"] == "c"
    for limit in (0, 13, 1200, TOOL_CHARS, 90000):
        assert sum(len(m["content"]) for m in view(messages, limit=limit) if m["role"] == "tool") <= limit
    with pytest.raises(ValueError):
        view(messages, limit=-1)


def test_preflight_keeps_session_open_and_respects_no_extra_paid_turn(checkout: Path):
    agent = session(checkout, EDIT, DONE + " && echo broken", "SUBMIT", turn_budget=0.025)
    result = agent.run("values.py should expose value=2")
    assert result["exit_status"] == "Submitted" and result["preflight"] == "unchanged"
    assert "+value=2" in result["submission"] and agent.n_calls == 3
    assert [e["submission"] for e in agent.events if "submission" in e] == ["rejected", "unchanged"]
    assert any("last turn" in e.get("notice", "") for e in agent.events)
    assert any("Submission rejected" in m.get("content", "") for m in agent.messages)
    assert agent.messages[-1]["extra"] == result and not agent.checkpoints["recovered"]


def test_invalid_explicit_submission_cannot_be_silently_replaced_on_limit(checkout: Path):
    agent = session(checkout, EDIT, DONE + " && echo malformed")
    result = agent.run()
    assert result["exit_status"] == "LimitsExceeded" and not result["submission"]
    assert not agent.checkpoints["recovered"] and agent.n_calls == 2


def test_empty_submission_and_explicit_abstention_have_priority(checkout: Path):
    for last in (DONE, "ABSTAIN"):
        agent = session(checkout, EDIT, last)
        assert agent.run() == {"exit_status": "Submitted", "submission": ""}
        assert not agent.checkpoints["recovered"]
        subprocess.run(["git", "restore", "--", "values.py"], cwd=checkout, check=True)


def test_no_patch_then_staged_edit_submits_validated_source_only(checkout: Path):
    agent = session(checkout, "SUBMIT", EDIT + " && git add values.py && echo assert False > test_values.py", "SUBMIT")
    result = agent.run()
    assert result["preflight"] == "source_only" and "test_values" not in result["submission"]
    assert "+value=2" in result["submission"]
    assert [e["submission"] for e in agent.events if "submission" in e] == ["empty", "source_only"]


def test_valid_edit_still_recoverable_on_limit_and_trajectory_preserved(checkout: Path):
    output = checkout / "session.json"
    agent = session(checkout, EDIT, output_path=output)
    result = agent.run("Fix values.py")
    meta = json.loads(output.read_bytes())
    assert result["submission_origin"] == "checkpoint" and "+value=2" in result["submission"]
    assert meta["messages"] == agent.messages and meta["member_a_budget"]["events"] == agent.events
    assert agent.n_calls == 1 and agent.model.current_index == 0


def test_syntax_error_can_be_fixed_in_session_and_failed_command_does_not_submit(checkout: Path):
    agent = session(checkout, "echo value= > values.py", "SUBMIT", EDIT, "SUBMIT")
    result = agent.run()
    assert result["exit_status"] == "Submitted" and "+value=2" in result["submission"]
    assert any(e.get("checkpoint") == "invalid" for e in agent.events)
    assert any(e.get("submission") == "rejected" for e in agent.events)
