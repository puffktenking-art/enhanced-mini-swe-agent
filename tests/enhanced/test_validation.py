import json
from pathlib import Path

from minisweagent.enhanced.repair.validation import (
    failure_signature,
    mentions_checkout_path,
    same_failure,
    suspected_environment,
)
from minisweagent.enhanced.repair.validation import test_argv as parse_test_argv
from tests.enhanced.test_repair_agent import edit, make_agent


def write_script(name, code):
    return "python - <<'WRITE_TEST'\nfrom pathlib import Path\n" + f"Path({name!r}).write_text({code!r}, encoding='utf-8')\nWRITE_TEST"


def finish():
    return ["git diff > patch.txt", "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt"]


def test_staged_reproduction_keeps_evidence_and_detects_later_edits(tmp_path):
    good = "from calc import total\ndef test_result():\n    assert total() == 2\n"
    run = "python -m pytest -v test_issue.py"
    submit = ["git diff HEAD > patch.txt", finish()[1]]
    commands = [edit(2), write_script("test_issue.py", good), run, "git add calc.py test_issue.py",
                write_script("test_issue.py", good.replace("== 2", "== 3")), *submit,
                write_script("test_issue.py", good), run, *submit]
    agent, _ = make_agent(tmp_path, commands)
    agent.config.step_limit = len(commands)
    result = agent.run("total should return two")
    assert [r["validation"]["qualified"] for r in agent.records] == [True, True]
    assert len(agent.baseline_checks) == 1
    assert [c["accepted"] for c in agent.submission_checks] == [False, True]
    assert result["exit_status"] == "Submitted" and "return 2" in result["submission"]
    assert "return 2" in (agent.shadow / "calc.py").read_text()


def test_commit_does_not_change_the_task_base_or_lose_tested_patch(tmp_path):
    commands = [edit(2), "python -m unittest test_calc", "git diff > patch.txt",
                "git -c user.name=Test -c user.email=test@example.invalid commit -qam candidate", finish()[1]]
    agent, _ = make_agent(tmp_path, commands)
    agent.config.step_limit = len(commands)
    assert agent.run("total should return two")["exit_status"] == "Submitted"
    assert agent.submission_checks[0]["patch_hash"] == agent.records[0]["patch_hash"]


def test_staging_helper_after_test_preserves_only_identical_source(tmp_path):
    script = "from calc import total\nassert total() == 2\n"
    submit = ["git diff HEAD > patch.txt", finish()[1]]
    commands = [edit(2), write_script("test_issue.py", script), "python test_issue.py",
                "git add calc.py test_issue.py", edit(3), *submit, edit(2), *submit]
    agent, _ = make_agent(tmp_path, commands)
    agent.config.step_limit = len(commands)
    result = agent.run("total should return two")
    assert result["exit_status"] == "Submitted"
    assert [c["qualified_tests"] for c in agent.submission_checks] == [0, 1]
    assert agent.records[0]["patch_hash"] != agent.submission_checks[-1]["patch_hash"]


def test_collection_error_requests_a_focused_retest(tmp_path):
    code = "from calc import total\nvalue = 2 / total()\ndef test_result():\n    assert value == 1\n"
    agent, _ = make_agent(tmp_path, [edit(2), write_script("test_issue.py", code),
                                     "python -m pytest -v test_issue.py", *finish()])
    agent.config.step_limit = 5
    assert agent.run("total should return two")["exit_status"] == "LimitsExceeded"
    assert "collection" in agent.submission_checks[0]["reason"]
    assert not agent.records[0]["validation"]["qualified"]


def test_environment_failure_matches_base_but_separate_behavior_test_is_required(tmp_path):
    script = "raise UnicodeEncodeError('ascii', '中文', 0, 2, 'ordinal not in range(128)')\n"
    agent, execution = make_agent(tmp_path, [write_script("test_env.py", script), edit(2),
        *["python test_env.py"] * 3, *finish(), "python -m unittest test_calc", *finish()], c_context=True)
    assert agent.run("total should return two")["exit_status"] == "Submitted"
    assert len(agent.baseline_checks) == 2  # cached environmental comparison plus behavior test
    assert all(r["validation"]["baseline"]["status"] == "matches_base" for r in agent.records[:3])
    assert all(r["same_state_failure_count"] == 0 and not r["validation"]["qualified"] for r in agent.records[:3])
    assert agent.submission_rejections == 1 and agent.records[-1]["validation"]["qualified"]
    assert "return 2" in (execution / "calc.py").read_text()
    for check in agent.baseline_checks:
        assert "return 0" in (Path(check["result"]["workspace"]) / "calc.py").read_text()
        assert check["result"]["source_isolated"]
    saved = json.loads(json.dumps(agent.serialize()))["info"]
    assert saved["b42"]["context_policy"] == "c_context_v1"
    assert saved["b46"]["policy_version"] == "differential_validation_v6"


def test_different_base_failure_is_not_waived_by_a_passing_regression_test(tmp_path):
    script = ("from calc import total\nif total() == 0:\n    raise ValueError('base bug')\n"
              "raise UnicodeEncodeError('ascii', '中文', 0, 2, 'ordinal not in range(128)')\n")
    agent, _ = make_agent(tmp_path, [write_script("test_env.py", script), edit(2), "python test_env.py",
        "python -m unittest test_calc", *finish(),
        write_script("test_env.py", "from calc import total\nassert total() == 2\n"), "python test_env.py", *finish()])
    assert agent.run("total should return two")["exit_status"] == "Submitted"
    assert agent.records[0]["validation"]["baseline"]["status"] == "compared"
    assert not agent.submission_checks[0]["accepted"] and "Unresolved" in agent.submission_checks[0]["reason"]
    assert agent.submission_checks[-1]["accepted"]


def test_smoke_command_and_repeated_rejections_do_not_stop_repair(tmp_path):
    agent, _ = make_agent(tmp_path, [write_script("test_smoke.py", "from calc import total\ntotal()\n"),
        edit(2), "python test_smoke.py", *finish(), *finish(), "python -m unittest test_calc", *finish()])
    assert agent.run("total should return two")["exit_status"] == "Submitted"
    assert agent.records[0]["passed"] and not agent.records[0]["validation"]["meaningful"]
    assert agent.submission_rejections == 2 and len(agent.baseline_checks) == 1


def test_submission_file_must_match_the_tested_current_source(tmp_path):
    agent, _ = make_agent(tmp_path, [edit(1), "git diff > patch.txt", edit(2), "python -m unittest test_calc",
        "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt", *finish()])
    assert agent.run("total should return two")["exit_status"] == "Submitted"
    assert agent.submission_rejections == 1 and "differs" in agent.submission_checks[0]["reason"]


def test_pytest_assertion_can_demonstrate_the_fix_without_an_explicit_exception_line(tmp_path):
    script = "from calc import total\ndef test_behavior():\n    assert total() == 2\n"
    agent, _ = make_agent(tmp_path, [write_script("test_behavior.py", script), edit(2),
        "python -m pytest -q test_behavior.py", *finish()])
    assert agent.run("total should return two")["exit_status"] == "Submitted"
    assert agent.records[0]["validation"]["qualified"]


def test_test_that_already_passes_base_is_only_regression_evidence(tmp_path):
    agent, _ = make_agent(tmp_path, [write_script("test_issue.py", "from calc import total\nassert total() >= 0\n"),
        edit(2), "python test_issue.py", *finish(), "python -m unittest test_calc", *finish()])
    assert agent.run("total should return two")["exit_status"] == "Submitted"
    assert agent.records[0]["validation"]["meaningful"] and not agent.records[0]["validation"]["qualified"]
    assert agent.submission_rejections == 1


def test_changed_reproduction_invalidates_previous_submission_evidence(tmp_path):
    good = "from calc import total\nassert total() == 2\n"
    agent, _ = make_agent(tmp_path, [write_script("test_issue.py", good), edit(2), "python test_issue.py",
        write_script("test_issue.py", "from calc import total\nassert total() == 3\n"), *finish(),
        write_script("test_issue.py", good), "python test_issue.py", *finish()])
    assert agent.run("total should return two")["exit_status"] == "Submitted"
    assert agent.submission_rejections == 1 and not agent.submission_checks[0]["accepted"]


def test_missing_base_fixture_is_not_accepted_as_behavior_reproduction(tmp_path):
    agent, _ = make_agent(tmp_path, [edit(2), "python -m unittest test_calc"],
                          base_source="def total():\n    return open('missing.fixture').read()\n")
    agent.config.step_limit = 2
    assert agent.run("total should return two")["exit_status"] == "LimitsExceeded"
    assert agent.records[0]["validation"]["meaningful"] and not agent.records[0]["validation"]["qualified"]
    assert "FileNotFoundError" in agent.records[0]["validation"]["baseline"]["result"]["output"]


def test_comparison_command_is_constrained_and_failure_identity_is_not_erased():
    assert parse_test_argv("pytest -q tests/test_a.py") == ["pytest", "-q", "tests/test_a.py"]
    assert not parse_test_argv("pytest; echo ok") and not parse_test_argv("rm -rf files")
    assert suspected_environment("UnicodeEncodeError: ascii")
    assert failure_signature("E   UnicodeEncodeError: ascii\nFAILED tests/test_a.py::test_a - error") != failure_signature(
        "E   UnicodeEncodeError: ascii\nFAILED tests/test_b.py::test_b - error")
    assert not same_failure({"returncode": 1, "output": "ValueError: original\nUnicodeEncodeError: ascii"},
                            {"returncode": 1, "output": "TypeError: new regression\nUnicodeEncodeError: ascii"})


def test_conda_executable_does_not_match_active_checkout_path():
    assert not mentions_checkout_path("pytest -- /opt/miniconda3/envs/testbed/bin/python", "/testbed")
    assert mentions_checkout_path('  File "/testbed/src/package.py", line 1', "/testbed")
    assert mentions_checkout_path(r'  File "D:\run\src\package.py", line 1', "D:/run")


def test_unchanged_candidate_with_inconclusive_base_comparison_is_provisional(tmp_path):
    absolute_test = (tmp_path / "execution" / "test_calc.py").as_posix()
    write_patch, submit = finish()
    commands = [edit(2), f"python -m pytest -q '{absolute_test}'", write_patch, submit, submit, submit]
    agent, _ = make_agent(tmp_path, commands)
    result = agent.run("total should return two")
    assert result["exit_status"] == "SubmittedUnverified"
    assert "+    return 2" in result["submission"]
    assert agent.records[0]["validation"]["baseline"]["status"] == "unavailable"
    assert [c["decision"] for c in agent.submission_checks] == ["retry_verification", "retry_verification", "provisional"]


def test_current_test_failure_blocks_provisional_even_on_repeat(tmp_path):
    absolute_test = (tmp_path / "execution" / "test_calc.py").as_posix()
    write_patch, submit = finish()
    failing = "from calc import total\nassert total() == 3\n"
    commands = [edit(2), f"python -m pytest -q '{absolute_test}'",
                write_script("test_other.py", failing), "python test_other.py", write_patch, submit, submit, submit]
    agent, _ = make_agent(tmp_path, commands)
    agent.config.step_limit = len(commands)
    result = agent.run("total should return two")
    assert result["exit_status"] == "LimitsExceeded"
    assert not result["submission"]
    assert [c["decision"] for c in agent.submission_checks] == ["rejected"] * 3
    assert all("Unresolved" in c["reason"] for c in agent.submission_checks)
