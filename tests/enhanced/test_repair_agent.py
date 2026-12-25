import json
import shutil
import subprocess

import pytest

from minisweagent.enhanced.repair_agent import RepairAgent, is_test_command
from minisweagent.environments.local import LocalEnvironment
from minisweagent.models.test_models import DeterministicModel, make_output


def make_agent(tmp_path, commands, *, deduplicate_context=False, c_context=False,
               base_source="def total():\n    return 0\n"):
    base = tmp_path / "base"
    base.mkdir()
    (base / "calc.py").write_bytes(base_source.encode())
    (base / "test_calc.py").write_text(
        "import unittest\nfrom calc import total\nclass TestCalc(unittest.TestCase):\n"
        "    def test_total(self):\n        self.assertEqual(total(), 2)\n", encoding="utf-8")
    for args in [("init", "-q"), ("config", "core.autocrlf", "false"), ("add", "."),
                 ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "base")]:
        subprocess.run(["git", "-C", str(base), *args], check=True, capture_output=True)
    revision = subprocess.check_output(["git", "-C", str(base), "rev-parse", "HEAD"], text=True).strip()
    execution = tmp_path / "execution"
    shutil.copytree(base, execution)
    model = DeterministicModel(outputs=[make_output("", [{"command": command}], 0) for command in commands])
    # Same-size edits can occur in one second and reuse stale timestamp-based bytecode.
    env = LocalEnvironment(cwd=str(execution), env={"PYTHONDONTWRITEBYTECODE": "1"})
    return RepairAgent(model, env, repository_root=str(base), base_commit=revision,
                       retrieval_variant="issue_graph", full_context=True, system_template="Repair code.",
                       instance_template="{{task}}", step_limit=30, cost_limit=1,
                       deduplicate_context=deduplicate_context, c_context=c_context), execution


def edit(value):
    return f'''python -c "from pathlib import Path; Path('calc.py').write_bytes(b'def total():\\n    return {value}\\n')"'''


@pytest.mark.parametrize(("deduplicate_context", "c_context"), [(False, False), (True, False), (False, True)])
def test_assertion_without_source_frame_keeps_mini_diagnosis_then_submits(tmp_path, deduplicate_context, c_context):
    agent, execution = make_agent(tmp_path, [edit(1), "python -m unittest test_calc", edit(2),
                                            "python -m unittest test_calc", "git diff > patch.txt",
                                            "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt"],
                                  deduplicate_context=deduplicate_context, c_context=c_context)
    result = agent.run("total should return two")
    assert result["exit_status"] == "Submitted" and "+    return 2" in result["submission"]
    assert agent.records[0]["passed"] is False and agent.records[1]["passed"] is True
    assert "retrieval" not in agent.records[0]
    assert agent.records[0]["routing"]["kind"] == "behavior_failure"
    assert "assertEqual(total(), 2)" in agent.records[0]["routing_excerpt"]
    assert "return 0" in (agent.repository_root / "calc.py").read_text()
    assert "return 2" in (execution / "calc.py").read_text()
    saved = json.loads(json.dumps(agent.serialize()))["info"]
    assert saved["b42"]["variant"] == "issue_graph" and saved["b42"]["injected"]
    events = [x["event"] for s in saved["b46"]["sessions"] for x in s["history"]]
    assert "test_failed" in events and "diagnosis_revise" in events and "test_passed" in events
    assert "diagnosis_new_location" not in events
    assert any(m.get("extra", {}).get("source") == "b46_policy" for m in agent.messages)
    if deduplicate_context:
        assert saved["b42"]["context_packing"]["requested"]
    if c_context:
        assert saved["b42"]["context_policy"] == "c_context_v1"
        assert saved["b42"]["injected_text"].startswith("C_CONTEXT_V1")
        assert "Current source" in agent.records[0]["routing_excerpt"]


def test_c_context_feedback_keeps_current_file_after_ast_failure(tmp_path):
    commands = [
        '''python -c "from pathlib import Path; Path('calc.py').write_bytes(b'def total(:\\n    return 1\\n')"''',
        "python -m unittest test_calc", edit(2), "python -m unittest test_calc", "git diff > patch.txt",
        "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt",
    ]
    agent, _ = make_agent(tmp_path, commands, c_context=True)
    assert agent.run("total should return two")["exit_status"] == "Submitted"
    first = agent.records[0]
    assert first["passed"] is False
    assert "retrieval" not in first
    assert first["routing"]["kind"] == "source_syntax"
    assert "def total(:" in first["routing_excerpt"]


def test_new_source_evidence_requests_v1_search_and_then_recovers(tmp_path):
    commands = [
        '''python -c "from pathlib import Path; Path('worker.py').write_bytes(b'def run():\\n    raise ValueError(\\\"bad worker\\\")\\n'); Path('calc.py').write_bytes(b'from worker import run\\ndef total():\\n    return run()\\n')"''',
        "python -m unittest test_calc", edit(2), "python -m unittest test_calc", "git diff > patch.txt",
        "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt",
    ]
    agent, _ = make_agent(tmp_path, commands)
    assert agent.run("total should return two")["exit_status"] == "Submitted"
    first = agent.records[0]
    assert first["routing"]["kind"] == "new_location" and "retrieval" in first
    assert any(h["path"] == "worker.py" for h in first["retrieval"]["hits"])
    assert len(agent.session.searches) == 2


def test_invalid_reproduction_script_routes_to_test_repair_without_search(tmp_path):
    commands = [
        '''python -c "from pathlib import Path; Path('test_repro.py').write_bytes(b'def broken(:\\n    pass\\n')"''',
        "python test_repro.py", edit(2), "python -m unittest test_calc", "git diff > patch.txt",
        "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt",
    ]
    agent, _ = make_agent(tmp_path, commands)
    assert agent.run("total should return two")["exit_status"] == "Submitted"
    assert agent.records[0]["routing"]["kind"] == "test_syntax"
    assert "retrieval" not in agent.records[0] and len(agent.session.searches) == 1


def test_zero_tests_cannot_verify_a_patch(tmp_path):
    commands = [edit(2), "python -m unittest discover -p absent_*.py", "python -m unittest test_calc",
                "git diff > patch.txt", "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt"]
    agent, _ = make_agent(tmp_path, commands)
    assert agent.run("total should return two")["exit_status"] == "Submitted"
    # unittest returns 5 on newer Python versions when discovery found no tests.
    assert agent.records[0]["returncode"] in {0, 5} and not agent.records[0]["passed"]
    assert "Ran 0 tests" in agent.records[0]["visible_output"]
    assert agent.records[0]["routing"]["kind"] == "test_setup"
    assert agent.records[1]["passed"]


def test_repeated_failed_candidate_is_stopped_by_existing_controller(tmp_path):
    agent, _ = make_agent(tmp_path, [edit(1), *["python -m unittest test_calc"] * 3])
    result = agent.run("total should return two")
    assert result["exit_status"] == "B46Stopped"
    assert "same failure repeated" in agent.messages[-1]["content"]
    assert len(agent.records) == 3 and agent.records[-1]["same_state_failure_count"] == 3


def test_same_error_after_changed_patches_does_not_stop_repair(tmp_path):
    write_test = '''python -c "from pathlib import Path; Path('test_fixed_error.py').write_bytes(b'raise ValueError(\\\"same failure\\\")\\n')"'''
    commands = [write_test]
    for value in (1, 3, 4):
        commands += [edit(value), "python test_fixed_error.py"]
    commands += [edit(2), "python -m unittest test_calc", "git diff > patch.txt",
                 "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt"]
    agent, _ = make_agent(tmp_path, commands)
    assert agent.run("total should return two")["exit_status"] == "Submitted"
    assert [r["passed"] for r in agent.records] == [False, False, False, True]
    assert len({r["patch_hash"] for r in agent.records[:3]}) == 3


def test_same_patch_can_be_checked_by_a_different_test(tmp_path):
    commands = [edit(1), "python -m unittest test_calc", "python -m unittest test_calc.TestCalc",
                edit(2), "python -m unittest test_calc", "git diff > patch.txt",
                "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt"]
    agent, _ = make_agent(tmp_path, commands)
    assert agent.run("total should return two")["exit_status"] == "Submitted"
    assert agent.records[0]["patch_hash"] == agent.records[1]["patch_hash"]
    assert agent.records[0]["command"] != agent.records[1]["command"]


def test_changed_untracked_test_does_not_count_as_a_stalled_source_state(tmp_path):
    commands = [edit(1)]
    for revision in range(3):
        commands += [f'''python -c "from pathlib import Path; Path('test_fixed_error.py').write_bytes(b'raise ValueError(\\\"same failure\\\")\\n# version {revision}\\n')"''',
                     "python test_fixed_error.py"]
    commands += [edit(2), "python -m unittest test_calc", "git diff > patch.txt",
                 "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt"]
    agent, _ = make_agent(tmp_path, commands)
    assert agent.run("total should return two")["exit_status"] == "Submitted"
    assert len({r["patch_hash"] for r in agent.records[:3]}) == 1
    assert len({r["source_state_hash"] for r in agent.records[:3]}) == 3


def test_visible_regression_restores_previous_snapshot_and_requires_retest(tmp_path):
    agent, execution = make_agent(tmp_path, [edit(2), "python -m unittest test_calc", edit(1),
                                            "python -m unittest test_calc", "python -m unittest test_calc",
                                            "git diff > patch.txt",
                                            "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt"])
    assert agent.run("total should return two")["exit_status"] == "Submitted"
    assert "return 2" in (execution / "calc.py").read_text()
    assert [r["passed"] for r in agent.records] == [True, False, True]
    events = [event.value for s in agent.sessions for event, _ in s.controller.history]
    assert "regression" in events and "rollback_done" in events


def test_empty_and_untested_submissions_are_not_accepted(tmp_path):
    agent, _ = make_agent(tmp_path, ["echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT", edit(2),
                                    "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT", "python -m unittest test_calc",
                                    "git diff > patch.txt", "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt"])
    assert agent.run("total should return two")["exit_status"] == "Submitted"
    assert agent.submission_rejections == 2
    assert [c["accepted"] for c in agent.submission_checks] == [False, False, True]


@pytest.mark.parametrize(("command", "expected"), [
    ("pytest -q tests/test_a.py", True), ("python -m unittest test_calc", True),
    ("python test_calc.py", True), ("# B46_TEST\npython custom.py", True),
    ("echo pytest", False), ("python -c 'print(1)'", False), ("git diff", False),
])
def test_visible_test_classification(command, expected):
    assert is_test_command(command) == expected
