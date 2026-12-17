from pathlib import Path

from minisweagent.enhanced.repair.trace_reset import ResetAgent
from tests.enhanced.test_trace_v2 import agent_for
from tests.enhanced.test_trace_v2 import repo as repo


def test_reset_preserves_workspace_and_cost_history(repo: Path):
    commands = ["echo value=1 > api.py"] + ["cat api.py"] * 4 + ["cat api.py"]
    agent = ResetAgent.from_template(agent_for(repo, commands))
    result = agent.run("edit")
    assert agent.reset_at == 5 and agent.n_calls == 6 and "+value=1" in result["submission"]
    assert sum(m["role"] == "tool" for m in agent.messages) == 6
    visible = [m for i, m in enumerate(agent.messages) if i not in agent.omit]
    assert visible[2]["extra"]["source"] == "loop_reset"
    assert [m["tool_call_id"] for m in visible if m["role"] == "tool"] == ["5"]
    assert agent.serialize()["info"]["reset_at"] == 5


def test_different_edits_with_identical_observations_never_reset(repo: Path):
    commands = ["echo value=2 >> api.py"] * 4
    agent = ResetAgent.from_template(agent_for(repo, commands))
    agent.run("edit")
    assert not agent.reset_at and len(agent.candidates) > 1
