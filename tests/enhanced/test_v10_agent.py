# ruff: noqa: PT006 -- parameter names follow AGENTS.md.
import json
import subprocess
from pathlib import Path

import pytest

from minisweagent.agents import get_agent
from minisweagent.enhanced.v10.agent import CheckpointAgent
from minisweagent.environments.local import LocalEnvironment
from minisweagent.models.test_models import DeterministicModel, make_output

EDIT = "echo value=2 > values.py"
DONE = "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"
ISSUE = "values.py returns the wrong value. Expected value=2."


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "values.py").write_text("value=1\n")
    subprocess.run(["git", "add", "values.py"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "-c", "user.name=dev", "-c", "user.email=dev@example.invalid", "commit", "-qm", "base"],
        cwd=tmp_path,
        check=True,
    )
    return tmp_path


def create(repo: Path, steps: list[list[dict]], **kwargs) -> CheckpointAgent:
    model = DeterministicModel(outputs=[make_output("step", actions, cost=0.01) for actions in steps])
    return get_agent(
        model,
        LocalEnvironment(cwd=str(repo)),
        {
            "agent_class": "minisweagent.enhanced.v10.agent.CheckpointAgent",
            "system_template": "Repair.",
            "instance_template": "{{ task }}",
            "step_limit": len(steps),
            **kwargs,
        },
    )


def action(command: str) -> list[dict]:
    return [{"command": command}]


def test_limit_after_edit_uses_no_more_model_calls_and_saves_identical_exit(repo: Path):
    path = repo / "trajectory.json"
    agent = create(repo, [action(EDIT)], output_path=path)
    result = agent.run(ISSUE)
    recorded = json.loads(path.read_text(encoding="utf-8"))
    assert result["exit_status"] == "LimitsExceeded" and result["submission_origin"] == "checkpoint"
    assert "+value=2" in result["submission"] and result["submission"].endswith("\n")
    assert agent.model.current_index == 0 and agent.n_calls == 1
    assert recorded["messages"][-1]["extra"] == result and recorded["info"]["submission"] == result["submission"]
    assert recorded["member_a_checkpoint"]["recovered"]
    assert recorded["member_a"]["issue"]["raw_issue"] == ISSUE
    assert recorded["messages"][1]["content"].count(ISSUE) == 1
    assert "Issue analysis (" not in recorded["messages"][1]["content"]


@pytest.mark.parametrize(
    ("last", "valid"),
    [
        ("echo value=3 > values.py", "+value=3"),
        ("echo value= > values.py", "+value=2"),
        ("git restore -- values.py", ""),
        ("echo x=1 > test_new.py && git add test_new.py", ""),
    ],
)
def test_last_safe_snapshot_respects_revert_and_exclusions(repo: Path, last: str, valid: str):
    agent = create(repo, [action(EDIT), action(last)])
    result = agent.run()
    assert agent.checkpoints["recovered"] == bool(valid)
    if valid:
        assert valid in result["submission"]
    else:
        assert result["submission"] == ""


@pytest.mark.parametrize(("status",), [("RepeatedFormatError",), ("TimeExceeded",), ("UserInterruption",)])
def test_exit_messages_preserve_reason_and_respect_interruptions(repo: Path, status: str):
    model = DeterministicModel(
        outputs=[
            make_output("edit", action(EDIT), cost=0.01),
            {"role": "exit", "content": status, "extra": {"exit_status": status, "submission": ""}},
        ]
    )
    agent = CheckpointAgent(
        model, LocalEnvironment(cwd=str(repo)), system_template="Repair.", instance_template="{{task}}"
    )
    result = agent.run(ISSUE)
    assert result["exit_status"] == status
    assert agent.checkpoints["recovered"] == (status != "UserInterruption")
    assert ("+value=2" in result["submission"]) == (status != "UserInterruption")


def test_explicit_submission_including_empty_is_authoritative(repo: Path):
    agent = create(repo, [action(EDIT), [{"command": DONE}, {"command": "echo should_not_run > late.py"}]])
    result = agent.run()
    assert result == {"exit_status": "Submitted", "submission": ""}
    assert not (repo / "late.py").exists() and not agent.checkpoints["recovered"]
    subprocess.run(["git", "restore", "--", "values.py"], cwd=repo, check=True)
    model_submit = DONE + " && echo explicit"
    agent = create(repo, [action(EDIT), action(model_submit)])
    result = agent.run()
    assert result["submission"].strip() == "explicit" and result["exit_status"] == "Submitted"
    assert not agent.checkpoints["recovered"]


def test_initial_dirty_tree_and_ordinary_exception_never_auto_submit(repo: Path):
    (repo / "values.py").write_text("value=55\n")
    agent = create(repo, [action(EDIT)])
    assert agent.run()["submission"] == "" and agent.checkpoints["status"] == "disabled"
    subprocess.run(["git", "restore", "--", "values.py"], cwd=repo, check=True)
    agent = create(repo, [action(EDIT)], step_limit=2)
    with pytest.raises(IndexError):
        agent.run()
    assert not agent.checkpoints["recovered"] and agent.messages[-1]["extra"]["submission"] == ""
