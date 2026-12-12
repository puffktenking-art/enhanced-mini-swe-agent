import json
import subprocess
from dataclasses import asdict

import pytest

from minisweagent.agents.default import DefaultAgent
from minisweagent.enhanced.repository.retrieval import retrieve
from minisweagent.enhanced.retrieval_agent import RetrievalAgent
from minisweagent.environments.local import LocalEnvironment
from minisweagent.models.test_models import DeterministicModel, make_output


class RecordingModel(DeterministicModel):
    def query(self, messages, **kwargs):
        self.received = list(messages)
        return super().query(messages, **kwargs)


@pytest.mark.parametrize("full_context", [False, True])
def test_original_and_b42_use_same_loop_with_real_repository(tmp_path, full_context):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "calc.py").write_text("def calculate_total(x, y):\n    return x - y\n")
    (repo / "helpers.py").write_text("\n".join(
        f"def calculate_total_{i}(x, y):\n    return x + y\n" for i in range(8)
    ))
    for args in (("init", "-q"), ("add", "."),
                 ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "base")):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    revision = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    for enhanced in (False, True):
        model = RecordingModel(outputs=[make_output("", [{"command": "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"}], 0)])
        agent_type = RetrievalAgent if enhanced else DefaultAgent
        extra = {"repository_root": str(repo), "base_commit": revision,
                 "full_context": full_context} if enhanced else {}
        agent = agent_type(model, LocalEnvironment(cwd=str(repo)), system_template="Repair code.",
                           instance_template="{{task}}", cost_limit=1, **extra)
        assert agent.run("calculate_total should add x and y")["exit_status"] == "Submitted"
        injected = [m for m in model.received if m.get("extra", {}).get("source") == "b42_initial_retrieval"]
        assert len(injected) == int(enhanced)
        if enhanced:
            assert "calc.py" in injected[0]["content"] and "return x - y" in injected[0]["content"]
            record = json.loads(json.dumps(agent.serialize()))["info"]["b42"]
            assert record["injected"] and record["context"]["revision"] == revision
            if full_context:
                expected = asdict(retrieve(repo, revision, "calculate_total should add x and y", 8, True))
                assert json.loads(record["injected_text"]) == json.loads(json.dumps(expected))
                assert len(record["selected_hits"]) == 8
                assert record["injected_text"] in injected[0]["content"]
            agent.base_commit = "wrong-revision"
            with pytest.raises(ValueError, match="base_commit"):
                agent.run("calculate_total should add x and y")
