# ruff: noqa: PT006 -- AGENTS.md requires tuple parameter names.

import json

import pytest

from minisweagent.agents import get_agent
from minisweagent.environments.local import LocalEnvironment
from minisweagent.models.test_models import DeterministicModel, make_output


@pytest.mark.parametrize(("structured",), [(True,), (False,)])
def test_mini_entry_point_preserves_task_and_accounts_for_calls(tmp_path, structured):
    issue = "Actual: empty values crash.\nExpected: return an empty list."
    model = DeterministicModel(
        outputs=[make_output("done", [{"command": "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"}])]
    )
    agent = get_agent(
        model,
        LocalEnvironment(cwd=str(tmp_path)),
        {
            "agent_class": "minisweagent.enhanced.task_agent.TaskAgent",
            "structured_issue": structured,
            "instance_template": "{{ task }}",
            "system_template": "Repair.",
            "output_path": tmp_path / "run.json",
            "step_limit": 1,
        },
    )
    assert agent.run(issue)["exit_status"] == "Submitted"
    recorded = json.loads((tmp_path / "run.json").read_text())
    assert recorded["info"]["model_stats"]["api_calls"] == 1
    if structured:
        assert recorded["member_a"]["issue"]["raw_issue"] == issue
        assert "Issue analysis" in recorded["messages"][1]["content"]
    else:
        assert "member_a" not in recorded
        assert recorded["messages"][1]["content"] == issue
