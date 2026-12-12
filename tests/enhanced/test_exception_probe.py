import json
import os
import sys
from pathlib import Path

import pytest

from minisweagent.enhanced.patch.mini_agent import FeedbackOptions
from minisweagent.enhanced.patch.visible_check import probe_kind
from minisweagent.models.test_models import DeterministicModel

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "experiments/patch_diagnosis"))
try:
    from mini_c_only import configuration, session
finally:
    sys.path.pop(0)


@pytest.mark.parametrize("code", [
    "try:\n    f()\nexcept Exception as ex:\n    assert isinstance(ex, TypeError)\nelse:\n    raise AssertionError('missing')",
    "assert ready\ntry:\n    f()\nexcept:\n    pass\nelse:\n    assert False",
    "assert ready\ntry:\n    f()\n    raise AssertionError\nexcept (BaseException,):\n    pass",
    "assert ready\nif run:\n    try:\n        f()\n    except Exception:\n        pass\n    else:\n        raise AssertionError",
])
def test_broad_exception_reproduction_is_not_evidence_of_regression(code):
    command = f"python - <<'PY'\n{code}\nPY"
    assert probe_kind(command) == "exception_probe"
    assert probe_kind(command, filter_probes=False) != "exception_probe"


@pytest.mark.parametrize("code", [
    "try:\n    f()\nexcept ValueError as e:\n    assert str(e)\nelse:\n    raise AssertionError",
    "with pytest.raises(TypeError):\n    f()\nassert count == 0",
    "try:\n    f()\nexcept Exception:\n    raise\nelse:\n    assert False",
    "try:\n    x = f()\nexcept Exception:\n    x = None\nelse:\n    assert x == 1",
    "assert f() == 'expected failure'",
])
def test_exception_detection_preserves_other_checks(code):
    assert probe_kind(f"python - <<'PY'\n{code}\nPY") == "example"


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
@pytest.mark.parametrize("diagnostics", [True, False])
def test_reproduction_does_not_displace_regression_or_require_baseline(tmp_path: Path, diagnostics):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    cfg = configuration()
    cfg["agent"]["feedback"] = FeedbackOptions(test_hints=False, diagnostics=diagnostics)
    inverse = ("import marshmallow as m\ntry:\n    m.FLAG\nexcept Exception as e:\n"
               "    print('observed')\n    assert isinstance(e, AttributeError)\nelse:\n    raise AssertionError")
    with session(task, tmp_path, cfg, DeterministicModel(outputs=[])) as agent:
        agent._action({"command": "C_CHECK\nfrom marshmallow import Schema\nassert callable(Schema)"})
        saved = agent.checks.copy()
        before = agent._action({"command": "C_CHECK\n" + inverse})
        assert before["returncode"] == 0 and "observed" in before["output"]
        assert ("INCONCLUSIVE" in before["output"]) == diagnostics
        assert saved == agent.checks and len(saved) == 1
        agent._action({"command": "echo 'FLAG = 1' >> src/marshmallow/__init__.py"})
        after = agent._action({"command": f"python - <<'PY'\n{inverse}\nPY"})
        assert after["returncode"] == 1 and "AssertionError" in after["output"]
        assert "Preserve baseline" not in after["output"] and not agent.failures
        assert agent.checks == saved
        agent._action({"command": "python -c 'import marshmallow as m; assert getattr(m, \"FLAG\", 0) == 1'"})
        assert "reproduction" in agent.checks
    events = [json.loads(s) for s in (tmp_path / "trace/events.jsonl").read_text().splitlines()]
    excluded = [e["check"] for e in events if e["event"] == "limited_check" and e["kind"] == "exception_probe"]
    assert len(excluded) == 2
    assert not any(e.get("check") in excluded and e["event"] == "register_check" for e in events)
    assert all(e["phase"] == "original" for e in events if e.get("check") in excluded and e["event"] == "visible_check")


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
@pytest.mark.parametrize("before_edit", [True, False])
def test_mixed_script_failing_on_original_is_still_retested(tmp_path: Path, before_edit):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    command = ("python - <<'PY'\nimport marshmallow as m\ntry:\n    m.NONEXISTENT_ATTRIBUTE\n"
               "except Exception as exc:\n    assert isinstance(exc, AttributeError)\n"
               "else:\n    raise AssertionError\nassert getattr(m, 'NEW_VALUE', 0) == 1\nPY")
    with session(task, tmp_path, configuration(), DeterministicModel(outputs=[])) as agent:
        if before_edit:
            assert agent._action({"command": command})["returncode"] == 1
        result = agent._action({"command": "echo 'NEW_VALUE = 1' >> src/marshmallow/__init__.py"})
        if not before_edit:
            result = agent._action({"command": command})
        assert "This example now passes" in result["output"]
        assert agent.checks["reproduction"][0] == command
        assert not agent.exception_probes


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_post_edit_probe_passed_on_original_is_not_a_regression(tmp_path: Path):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    command = ("python - <<'PY'\nimport marshmallow as m\ntry:\n    m.NEW_VALUE\n"
               "except Exception as exc:\n    assert isinstance(exc, AttributeError)\n"
               "else:\n    raise AssertionError\nPY")
    with session(task, tmp_path, configuration(), DeterministicModel(outputs=[])) as agent:
        agent._action({"command": "echo 'NEW_VALUE = 1' >> src/marshmallow/__init__.py"})
        result = agent._action({"command": command})
        assert "INCONCLUSIVE" in result["output"] and "AssertionError" in result["output"]
        assert not agent.checks and not agent.failures
    events = [json.loads(s) for s in (tmp_path / "trace/events.jsonl").read_text().splitlines()]
    assert [e["phase"] for e in events if e["event"] == "visible_check"] == ["original"]
    assert all(e.get("regression_status") != "confirmed" for e in events)
