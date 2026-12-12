import os
from pathlib import Path

import pytest

from minisweagent.enhanced.patch.mini_agent import FeedbackOptions
from minisweagent.enhanced.patch.review import change_review
from minisweagent.models.test_models import DeterministicModel

from experiments.patch_diagnosis.mini_c_only import configuration, session


def test_review_points_to_removed_global_in_nested_function():
    diff = "--- a/lib/core.py\n+++ b/lib/core.py\n@@ -1,2 +1 @@\n-backend = connect()\n def send():\n"
    src = "def send():\n    def inner():\n        return backend.send()\n    return inner()\n"
    kind, message = change_review(diff, {"lib/core.py": src}.__getitem__)
    assert kind == "binding" and "backend" in message and "lib/core.py" in message
    for safe in ["backend = object()\n" + src, src.replace("send():", "send(backend):"),
                 "from lib import backend\n" + src, "def send():\n    return self.backend\n"]:
        assert change_review(diff, {"lib/core.py": safe}.__getitem__)[0] != "binding"


@pytest.mark.parametrize(("addition", "kind"), [
    ("    except ValueError:", "exception"),
    ("    def export(self):", "interface"),
    ("    if value is None:", "branch"),
    ("    # if this is not a condition", "contract"),
])
def test_review_variant_does_not_require_extra_file_reads(addition: str, kind: str):
    diff = "--- a/m.py\n+++ b/m.py\n@@ -1 +1,2 @@\n call()\n+" + addition
    result, message = change_review(diff, {}.__getitem__)
    assert result == kind and 40 < len(message) <= 220


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_review_is_once_per_run_and_never_approves_or_blocks_a_patch(tmp_path: Path):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    config = configuration(feedback=FeedbackOptions(review=True))
    with session(task, tmp_path, config, DeterministicModel(outputs=[])) as agent:
        cmd = {"command": "echo 'FLAG = True' >> src/marshmallow/__init__.py"}
        assert "C review" in agent._action(cmd)["output"]
        assert "C review" not in agent._action(cmd)["output"]
        assert "C review" not in agent._action({"command": "C_RESTORE 1"})["output"]
        assert agent.index == 1 and agent.n_calls == 0 and agent.rejected == 0
