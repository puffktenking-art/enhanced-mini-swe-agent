from pathlib import Path

import pytest

from minisweagent.enhanced.guidance import COMBINED, DYNAMIC, LIGHT, GuidedAgent, guidance
from minisweagent.enhanced.repository.retrieval import RepositoryIndex
from minisweagent.enhanced.repository.shared_context import local_encoding
from minisweagent.environments.local import LocalEnvironment
from minisweagent.models.test_models import DeterministicModel, make_output


@pytest.mark.parametrize(
    ("variant", "initial", "updates"),
    [
        (LIGHT, 1, 0),
        (DYNAMIC, 0, 1),
        (COMBINED, 0, 1),
    ],
)
def test_real_loop_only_injects_new_source_evidence(tmp_path: Path, variant: str, initial: int, updates: int):
    if not local_encoding():
        pytest.skip("Requires o200k_base")
    (tmp_path / "body.py").write_text("def parse_stream():\n    return False\n", encoding="utf-8")
    task = "unexpected error"
    report = guidance(RepositoryIndex.create(tmp_path, "base"), task, variant)
    commands = ["echo body.py:2", "echo body.py:2", "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"]
    model = DeterministicModel(outputs=[make_output("", [{"command": c}], 0) for c in commands])
    agent = GuidedAgent(
        model,
        LocalEnvironment(cwd=str(tmp_path)),
        hints=report,
        system_template="repair",
        instance_template="{{task}}",
        step_limit=3,
    )
    assert agent.run(task)["exit_status"] == "Submitted"
    sources = [m.get("extra", {}).get("source") for m in agent.messages]
    assert sources.count("b42_initial_retrieval") == initial
    assert sources.count("b42_follow_up") == updates
    stats = agent.serialize()["info"]["b42_delivery"]
    assert len(stats["updates"]) == updates
    if updates:
        assert "body.py:1 parse_stream" in stats["updates"][0]["text"]
        assert sources.index("b42_follow_up") > 2
    assert agent.n_calls == 3
