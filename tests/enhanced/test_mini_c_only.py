import json
import os
import sys
from pathlib import Path

import pytest

from minisweagent.enhanced.contracts import PatchCandidate
from minisweagent.enhanced.patch.visible_check import replayable_check
from minisweagent.enhanced.patch.validator import PatchError
from minisweagent.exceptions import FormatError
from minisweagent.models.test_models import DeterministicModel, make_output
from minisweagent.models.utils.actions_toolcall import parse_toolcall_actions

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "experiments/patch_diagnosis"))
try:
    from mini_c_only import configuration, session
finally:
    sys.path.pop(0)


def test_same_check_requires_a_standalone_immutable_invocation():
    check = "python -c 'assert is_valid()'"
    here = "python - <<'PY'\nassert is_valid()\nPY"
    assert replayable_check(check) == (check, False)
    assert replayable_check("# C_CHECK\ncd /testbed && " + here) == (here, True)
    assert replayable_check("cd /testbed && " + here) == (here, False)
    assert replayable_check("python -m pytest -q tests/t.py::test_value")[0]
    assert all(not replayable_check(cmd)[0] for cmd in (
        "python /tmp/repro.py", "python -c 'print(0)'", check + " || true", 'python -c "assert $VAR"',
        "rg 'pytest' src", "pytest t.py | head", here + "\necho changed\nPY", here.replace("'PY'", "PY"),
    ))


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_c_checks_the_same_program_after_edits_and_gives_one_revision_opportunity(tmp_path: Path):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    path = "src/marshmallow/__init__.py"
    assertion = "from marshmallow import Schema\nassert callable(Schema)"
    submit = "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt"
    commands = [
        "C_CHECK\n" + assertion, "C_CHECK\nprint(1)", f"echo 'Schema = None' >> {path}",
        f"git diff HEAD -- {path} > patch.txt", submit, "C_RESTORE 0",
        "cat > /tmp/probe.py <<'PY'\nprint('visible mismatch')\nraise SystemExit(1)\nPY\npython /tmp/probe.py",
        "rg -q 'no_such_symbol_52019' src", f"echo '# keep behavior' >> {path}",
        f"git diff HEAD -- {path} > patch.txt", submit,
    ]
    model = DeterministicModel(outputs=[make_output("", [{"command": cmd}], cost=0.001) for cmd in commands])
    with session(task, tmp_path, configuration(), model) as agent:
        info = agent.run("Preserve the public Schema constructor.")
    assert info["exit_status"] == "Submitted" and "+# keep behavior" in info["submission"] and "+Schema = None" not in info["submission"]
    events = [json.loads(line) for line in (tmp_path / "trace/events.jsonl").read_text().splitlines()]
    checks = [e for e in events if e["event"] == "visible_check"]
    assert [(e["snapshot"], e["status"], e["baseline"]) for e in checks] == [
        (0, "PASSED", None), (1, "FAILED", "PASSED"), (0, "PASSED", None), (2, "PASSED", "PASSED"),
    ]
    assert len({e["check"] for e in checks}) == 1 and sum(e["event"] == "submission_review" for e in events) == 1
    diagnoses = [e for e in events if e["event"] == "diagnosis"]
    assert len(diagnoses) == 5 and diagnoses[1]["category"] == "Regression" and diagnoses[1]["regression_status"] == "confirmed"
    assert diagnoses[3]["hypothesis"] == "unknown" and any("visible mismatch" in line for line in diagnoses[3]["evidence"])
    assert agent.n_calls == len(commands)


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_native_heredoc_calibrates_after_edit_and_mutating_check_restores_candidate(tmp_path: Path):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    path = "src/marshmallow/__init__.py"
    commands = [
        f"echo 'EXAMPLE_FLAG = 1' >> {path}",
        "cd /testbed && python - <<'PY'\nimport marshmallow\nassert marshmallow.EXAMPLE_FLAG == 1\nPY",
        f"# C_CHECK\npython - <<'PY'\nfrom pathlib import Path\nPath('{path}').write_text('')\nassert True\nPY",
        f"git diff HEAD -- {path} > patch.txt", "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt",
    ]
    model = DeterministicModel(outputs=[make_output("", [{"command": cmd}], cost=0.001) for cmd in commands])
    with session(task, tmp_path, configuration(), model) as agent:
        info = agent.run("Define a public constant.")
    events = [json.loads(line) for line in (tmp_path / "trace/events.jsonl").read_text().splitlines()]
    checks = [(e["phase"], e["snapshot"], e["status"], e["baseline"]) for e in events if e["event"] == "visible_check"]
    assert checks == [("original", 0, "FAILED", None), ("native", 1, "PASSED", "FAILED")]
    assert any(e["event"] == "restore_after_check" and e["number"] == 1 for e in events)
    assert info["exit_status"] == "Submitted" and "+EXAMPLE_FLAG = 1" in info["submission"]
    assert agent.n_calls == len(commands) and len(agent.history) == 1


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
@pytest.mark.parametrize(("limit", "reviews"), [(8, 1), (4, 0)])
def test_unfixed_public_reproduction_is_reported_without_stranding_a_submission(tmp_path: Path, limit: int, reviews: int):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    path = "src/marshmallow/__init__.py"
    submit = "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt"
    check = ("# C_CHECK\npython - <<'PY'\nfrom marshmallow import Schema, fields\n"
             "class Event(Schema):\n    times = fields.List(fields.DateTime())\nassert isinstance(Event(), Schema)\nPY")
    commands = [check, f"echo '# candidate comment' >> {path}", f"git diff HEAD -- {path} > patch.txt", submit]
    model = DeterministicModel(outputs=[make_output("", [{"command": cmd}], cost=0.001) for cmd in [*commands, submit]])
    config = configuration()
    config["agent"]["step_limit"] = limit
    with session(task, tmp_path, config, model) as agent:
        info = agent.run("Allow a DateTime field inside a List when constructing the schema.")
    events = [json.loads(line) for line in (tmp_path / "trace/events.jsonl").read_text().splitlines()]
    assert sum(e["event"] == "submission_review" for e in events) == reviews
    diagnosis = [e for e in events if e["event"] == "diagnosis"][-1]
    assert diagnosis["error_type"] == "AttributeError" and diagnosis["regression_status"] == "pre_existing"
    assert diagnosis["hypothesis"] == "unknown" and "fields.py" in diagnosis["suggestion"]
    assert info["exit_status"] == "Submitted" and agent.n_calls == 4 + reviews


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_revised_native_probe_replaces_failed_import_and_preserves_issue_check(tmp_path: Path):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    path = "src/marshmallow/__init__.py"
    commands = [
        "# C_CHECK\npython - <<'PY'\nfrom marshmallow import BadProbeName\nassert BadProbeName\nPY",
        "python -c 'import marshmallow as m; assert getattr(m, \"PUBLIC_FLAG\", None) == 1'",
        "python -c 'import marshmallow as m; assert callable(m.Schema)'",
        f"echo 'PUBLIC_FLAG = 1' >> {path}",
        f"git diff HEAD -- {path} > patch.txt", "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt",
    ]
    model = DeterministicModel(outputs=[make_output("", [{"command": cmd}], cost=0.001) for cmd in commands])
    with session(task, tmp_path, configuration(), model) as agent:
        info = agent.run("Define PUBLIC_FLAG without changing the Schema API.")
    events = [json.loads(line) for line in (tmp_path / "trace/events.jsonl").read_text().splitlines()]
    checks = [e for e in events if e["event"] == "visible_check"]
    assert [e["status"] for e in checks] == ["INCONCLUSIVE", "FAILED", "PASSED", "PASSED"]
    assert checks[-1]["check"] == checks[1]["check"] and checks[-1]["baseline"] == "FAILED"
    assert not agent.reviewed_submission and info["exit_status"] == "Submitted"


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_missing_tool_guidance_follows_checkout_without_auto_submitting(tmp_path: Path):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    path = "src/marshmallow/__init__.py"
    cfg = configuration()

    def missing_tool() -> dict:
        with pytest.raises(FormatError) as error:
            parse_toolcall_actions([], format_error_template=cfg["model"]["format_error_template"])
        return error.value.messages[0]

    with session(task, tmp_path, cfg, DeterministicModel(outputs=[])) as agent:
        agent.add_messages(missing_tool())
        assert "inspect the workspace" in agent.messages[-1]["content"]
        agent._action({"command": f"echo 'PUBLIC_FLAG = 1' >> {path}"})
        message = missing_tool()
        message["extra"]["cost"] = 0.001
        agent.add_messages(message)
        assert f"git diff HEAD -- {path} > patch.txt" in agent.messages[-1]["content"]
        assert "COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT" in agent.messages[-1]["content"]
        assert agent.messages[-1]["extra"] == {"interrupt_type": "FormatError", "cost": 0.001}
        agent._action({"command": "C_RESTORE 0"})
        agent.add_messages(missing_tool())
        assert "C_RESTORE" in agent.messages[-1]["content"] and "patch.txt" not in agent.messages[-1]["content"]
        assert agent.n_calls == 0 and agent.tools == 2
    events = [json.loads(line) for line in (tmp_path / "trace/events.jsonl").read_text().splitlines()]
    assert [e["snapshot"] for e in events if e["event"] == "format_guidance"] == [0, 1, 0]
    assert not any(e["event"] == "export" for e in events)


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_unverified_submission_gets_one_review_even_with_two_submit_actions(tmp_path: Path):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    path = "src/marshmallow/__init__.py"
    submit = "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt"
    actions = [
        [f"echo 'PUBLIC_FLAG = 1' >> {path}"], [f"git diff HEAD -- {path} > patch.txt"], [submit, submit],
        ["python -c 'import marshmallow as m; assert m.PUBLIC_FLAG == 1'"], [submit],
    ]
    model = DeterministicModel(outputs=[make_output("", [{"command": c} for c in step], cost=0.001) for step in actions])
    with session(task, tmp_path, configuration(), model) as agent:
        info = agent.run("Define PUBLIC_FLAG.")
    events = [json.loads(line) for line in (tmp_path / "trace/events.jsonl").read_text().splitlines()]
    assert [e["reason"] for e in events if e["event"] == "submission_review"] == ["unverified"]
    assert [(e["phase"], e["status"]) for e in events if e["event"] == "visible_check"] == [
        ("original", "FAILED"), ("native", "PASSED"),
    ]
    assert info["exit_status"] == "Submitted" and agent.n_calls == len(actions)


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_native_agent_runs_c_diagnosis_validation_rollback_and_submission(tmp_path: Path):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    path = "src/marshmallow/__init__.py"
    plan = {"target_symbols": ["FLAG"], "steps": ["set flag"], "expected_effect": "flag defined", "risk": "low"}
    commands = [
        "python -c 'assert False, 42'",
        f"# C_PLAN {json.dumps(plan)}\necho 'FLAG = 1' >> {path}",
        f"echo 'FLAG = 2' >> {path}",
        "C_RESTORE 1",
        "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && echo 'invalid submission'",
        f"git diff HEAD -- {path} > patch.txt",
        "cat patch.txt",
        "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt",
        "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt",
    ]
    model = DeterministicModel(outputs=[make_output("", [{"command": cmd}], cost=0.001) for cmd in commands])
    with session(task, tmp_path, configuration(), model) as agent:
        result = agent.run("Add a constant.")
        assert result["exit_status"] == "Submitted"
        assert "+FLAG = 1" in result["submission"] and "+FLAG = 2" not in result["submission"]
        assert agent.n_calls == len(commands) and agent.history[0].plan.steps == plan["steps"]
        assert agent.rejected == 1 and agent.diagnoses >= 1
        assert agent.reviewed_submission and any("Your check still fails" in m.get("content", "") for m in agent.messages)
        assert any("C diagnosis" in m.get("content", "") for m in agent.messages)
        assert any("C rejected the submission" in m.get("content", "") for m in agent.messages)
        assert agent.versions.current().snapshot_id == agent.saved[1][1].snapshot_id
        assert agent.env.container_id != agent.versions._worker.env.container_id
        # A syntax warning must leave the worker's JSON readable. Actual syntax errors still reject the edit.
        versions = agent.versions
        versions.restore(versions.base_revision)
        header = "diff --git a/extra.py b/extra.py\nnew file mode 100644\n--- /dev/null\n+++ b/extra.py\n@@ -0,0 +1 @@\n"
        warning = PatchCandidate.create(versions.base_revision, header + "+def f(x): return x is 1\n", reason="warning")
        assert versions.validate(warning) == {"extra.py": "A"}
        invalid = PatchCandidate.create(versions.base_revision, header + "+def f(:\n", reason="invalid")
        with pytest.raises(PatchError, match="SyntaxError"):
            versions.validate(invalid)
