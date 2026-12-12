import json
import os
from pathlib import Path

import pytest

from experiments.patch_diagnosis.mini_c_only import configuration, session
from minisweagent.enhanced.patch.mini_agent import FeedbackOptions
from minisweagent.enhanced.patch.visible_check import separate_checks
from minisweagent.models.test_models import DeterministicModel, make_output

CHECK = "python - <<'PY'\nimport marshmallow as m\nassert m.MY_FEATURE == 1\nPY"


@pytest.mark.parametrize(("follow",), [
    ("git diff",),
    ("git diff HEAD -- lib/src.py > patch.txt",),
    ("python -m pytest -q tests/test_fields.py -k 'fields or validate'",),
])
def test_isolate_one_quoted_assertion_before_an_independent_inspection(follow):
    combined = f"cd /testbed && {CHECK}\ncd /testbed && {follow}"
    assert separate_checks(combined) == (CHECK, follow)
    for invalid in [combined.replace("'PY'", "PY"), combined.replace("assert", "print"),
                    combined.replace("assert", "assert !"), combined.replace("assert", "PY\nassert")]:
        assert separate_checks(invalid) is None


@pytest.mark.parametrize(("follow",), [
    ("git diff && echo after",), ("git diff > src/main.py",), ("git diff --output=patch.txt",),
    ("git diff\nC_SUBMIT 1",), ("python -m pytest --collect-only tests/test_lib.py",),
    ("echo $?",), ("cat file",), ("git diff | cat",), ("pytest; echo done",),
])
def test_leave_other_compound_commands_alone(follow):
    assert separate_checks(f"{CHECK}\n{follow}") is None


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_later_success_cannot_hide_an_assertion_and_the_same_check_is_replayed(tmp_path: Path):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    commands = [CHECK + "\ngit diff", "echo 'MY_FEATURE = 1' >> src/marshmallow/__init__.py",
                CHECK + "\ngit diff -- src/marshmallow/__init__.py", CHECK + "\npytest -q absent.py"]
    model = DeterministicModel(outputs=[make_output("", [{"command": c}], cost=0.001) for c in commands])
    config = configuration(feedback=FeedbackOptions(preview=True, separate_checks=True))
    with session(task, tmp_path, config, model) as agent:
        first = agent.step()[0]
        assert "C inline check exited 1. Follow-up exited 0." in first["content"]
        assert "C check FAILED" in first["content"] and first["extra"]["returncode"] == 1
        second = agent.step()[0]["content"]
        assert "C check PASSED" in second and "Original check: FAILED." in second
        third = agent.step()[0]["content"]
        assert "C inline check exited 0. Follow-up exited 0." in third and "+MY_FEATURE = 1" in third
        fourth = agent.step()[0]["content"]
        assert "C inline check exited 0. Follow-up exited 4." in fourth
        assert [m["extra"]["returncode"] for m in agent.messages if "raw_output" in m.get("extra", {})] == [1, 0, 0, 4]
        assert agent.n_calls == agent.tools == 4
    log = [json.loads(line) for line in (tmp_path / "trace/events.jsonl").read_text().splitlines()]
    assert [(e["first"], e["second"]) for e in log if e["event"] == "separate_checks"] == [(1, 0), (0, 0), (0, 4)]
    assert [e["status"] for e in log if e.get("phase") == "after_edit" and e["event"] == "visible_check"] == ["PASSED"]
