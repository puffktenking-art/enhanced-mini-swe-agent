"""Integration tests use the same real two-container C vault as a paid run."""

import os
from contextlib import ExitStack
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("B_PAIRED_DATA") is None, reason="requires a staged C checkout and cached dev data"
)


def make_agent(stack: ExitStack, tmp_path: Path, commands: list[str], arm: str = "BC-Paired"):
    from b_runtime import image_for, public_task, workspace
    from b_trial import agent_for
    from minisweagent.enhanced.patch.mini_agent import FeedbackOptions

    if arm.endswith("-Preview") and not hasattr(FeedbackOptions, "preview"):
        pytest.skip("The pinned C version predates numbered previews")
    from minisweagent.config import get_config_from_spec
    from minisweagent.models.test_models import DeterministicModel, make_output
    from minisweagent.run.benchmarks.swebench import DEFAULT_CONFIG_FILE

    data = Path(os.environ["B_PAIRED_DATA"])
    task = public_task(data, "pydicom__pydicom-1694")
    pin = image_for(task)
    env = stack.enter_context(workspace(task, pin))
    model = DeterministicModel(outputs=[make_output("", [{"command": c}], 0) for c in commands])
    return agent_for(stack, env, model, task, get_config_from_spec(DEFAULT_CONFIG_FILE), data, tmp_path, arm, pin)


BASE = "pydicom/__init__.py"
INTENT = "python - <<'PY'\nimport pydicom\nassert getattr(pydicom,'_repair_demo',None)==17\nPY"
CONTROL = "python - <<'PY'\nimport pydicom\nassert getattr(pydicom,'_compatible',True)\nPY"
FIRST = f"echo '_repair_demo = 17' >> {BASE}"
SECOND = f"echo '_compatible = False' >> {BASE}"
SUBMIT = "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt"


def test_known_regression_restores_after_same_inputs_pass_again(tmp_path):
    commands = [INTENT, CONTROL, FIRST, SECOND, "git diff HEAD > patch.txt", SUBMIT]
    with ExitStack() as stack:
        agent = make_agent(stack, tmp_path, commands)
        final = agent.run("Make the example attribute 17 without changing the control.")
        assert final["exit_status"] == "Submitted"
        assert "_repair_demo = 17" in final["submission"] and "_compatible = False" not in final["submission"]
        assert agent.index == agent.restored == 1
        assert agent.paired_summary(final["submission"])["verification_status"] == "pass"
        assert agent.retested >= 4
        assert agent.versions.current().snapshot_id == agent.saved[1][1].snapshot_id


def test_combined_diff_and_pytest_do_not_prove_the_issue(tmp_path):
    command = "git diff HEAD > patch.txt && sed -n '1,20p' patch.txt && python -m pytest -q pydicom/tests/test_json.py -k 'suppress_invalid_tags'"
    with ExitStack() as stack:
        agent = make_agent(stack, tmp_path, [FIRST, command, SUBMIT])
        final = agent.run("Make the example attribute 17.")
        assert agent.split_count == 1 and "regression" in agent.checks
        assert agent.paired_summary(final["submission"])["verification_status"] == "unknown"
        assert agent.n_calls == 3


def test_one_repair_opportunity_if_no_verified_fallback_exists(tmp_path):
    prepare = "git diff HEAD > patch.txt"
    commands = [
        INTENT,
        CONTROL,
        FIRST + " && " + SECOND,
        prepare,
        SUBMIT,
        "sed -i '/^_compatible = False$/d' " + BASE,
        prepare,
        SUBMIT,
    ]
    with ExitStack() as stack:
        agent = make_agent(stack, tmp_path, commands)
        final = agent.run("Repair the example without changing the control.")
        assert agent.retried and agent.restored is None and len(agent.reviews) == 2
        assert agent.n_calls == len(commands)
        assert "_repair_demo = 17" in final["submission"] and "_compatible = False" not in final["submission"]
        assert agent.paired_summary(final["submission"])["verification_status"] == "pass"


def test_export_of_only_some_changed_files_gets_its_own_evidence(tmp_path):
    commands = [
        INTENT,
        CONTROL,
        FIRST + " && echo '# unrelated' > b_extra.py && git add b_extra.py",
        "git diff HEAD -- " + BASE + " > patch.txt",
        SUBMIT,
    ]
    with ExitStack() as stack:
        agent = make_agent(stack, tmp_path, commands)
        final = agent.run("Submit just the repair without the extra file.")
        assert final["exit_status"] == "Submitted"
        assert "b_extra.py" not in final["submission"]
        assert agent.index == 2 and agent.retested == 2
        assert agent.paired_summary(final["submission"])["verification_status"] == "pass"


def test_stalled_patch_is_saved_without_claiming_it_passes(tmp_path):
    from b_bc import summary

    with ExitStack() as stack:
        agent = make_agent(stack, tmp_path, [FIRST] + ["git diff HEAD"] * 15, "BC-Flow")
        final = agent.run("Make the example attribute 17.")
        assert final["exit_status"] == "SubmittedUnverified"
        assert agent.n_calls == 11 and agent.stall.warned and agent.recovered == "stalled"
        assert agent.paired_summary(final["submission"])["verification_status"] == "unknown"
        assert summary(agent, final["submission"])["aligned"]


def test_verified_snapshot_recovered_at_step_limit_with_a_combined_check(tmp_path):
    preview = "git diff HEAD > patch.txt && cat patch.txt && printf '\\n---\\n' && "
    commands = [CONTROL, FIRST, preview + INTENT]
    with ExitStack() as stack:
        agent = make_agent(stack, tmp_path, commands, "BC-Flow")
        agent.config.step_limit = len(commands)
        final = agent.run("Make the example attribute 17 without changing the control.")
        assert agent.split_count == 1 and agent.recovered == "LimitsExceeded"
        assert final["exit_status"] == "SubmittedVerified"
        assert agent.paired_summary(final["submission"])["verification_status"] == "pass"


@pytest.mark.parametrize(
    ("commands", "index"), [([CONTROL, SECOND], 1), ([INTENT, SECOND], 1), ([FIRST, "C_RESTORE 0"], 0)]
)
def test_failed_or_restored_edits_not_recovered_at_limit(tmp_path, commands, index):
    with ExitStack() as stack:
        agent = make_agent(stack, tmp_path, commands, "BC-Flow")
        agent.config.step_limit = len(commands)
        final = agent.run("Avoid submitting a failed or stale change.")
        assert final["submission"] == "" and final["exit_status"] == "LimitsExceeded"
        assert not agent.recovered and agent.index == index


def test_manual_resubmission_cannot_bypass_a_confirmed_regression(tmp_path):
    commands = [CONTROL, SECOND, "git diff HEAD > patch.txt", SUBMIT, SUBMIT]
    with ExitStack() as stack:
        agent = make_agent(stack, tmp_path, commands, "BC-Flow")
        final = agent.run("Keep the public behavior unchanged.")
        assert agent.retried and agent.retested == 4
        assert final["exit_status"] == "ConfirmedRegression"
        assert final["submission"] == "" and agent.paired_summary("")["verification_status"] == "unknown"


def test_masked_assertion_replayed_on_exact_patch_and_repaired_only_once(tmp_path):
    partial = f"echo '_repair_demo = 12' >> {BASE}"
    prepare = "git diff HEAD > patch.txt"
    commands = [
        CONTROL,
        partial,
        INTENT + "\ngit diff HEAD",
        prepare,
        SUBMIT,
        f"sed -i 's/_repair_demo = 12/_repair_demo = 17/' {BASE}",
        prepare,
        SUBMIT,
    ]
    with ExitStack() as stack:
        agent = make_agent(stack, tmp_path, commands, "BC-Recheck")
        final = agent.run("Set the example attribute to 17 and keep the control.")
        assert agent.retry_issue and agent.replayed == [agent.retry_issue]
        assert agent.retested == 4 and len(agent.reviews) == 2
        assert agent.paired_summary(final["submission"])["verification_status"] == "pass"
        assert "_repair_demo = 17" in final["submission"]


def test_bundled_editor_is_never_replayed_as_a_test(tmp_path):
    editor = "python - <<'PY'\nfrom pathlib import Path\np=Path('pydicom/__init__.py')\nassert p.is_file()\np.write_text(p.read_text()+'\\n_repair_demo = 17\\n')\nPY"
    commands = [editor + "\n" + INTENT + "\ngit diff HEAD", "git diff HEAD > patch.txt", SUBMIT]
    with ExitStack() as stack:
        agent = make_agent(stack, tmp_path, commands, "BC-Recheck")
        final = agent.run("Set the example attribute to 17.")
        assert not agent.retried and agent.retested == 2
        assert agent.checks == {"reproduction": (INTENT, "native")}
        assert agent.paired_summary(final["submission"])["verification_status"] == "unknown"
        assert final["submission"].count("_repair_demo = 17") == 1


@pytest.mark.parametrize(("arm", "compact"), [("BC-Compact", True), ("BC-Guard", False)])
def test_correct_default_with_failing_custom_setting_is_rechecked(tmp_path, arm, compact):
    from minisweagent.enhanced.patch.mini_agent import GUIDE

    from minisweagent.enhanced.repair.progress import CHECK_GUIDE

    custom = INTENT.replace("_repair_demo", "_custom_result")
    prepare = "git diff HEAD > patch.txt"
    commands = [
        CONTROL,
        INTENT,
        FIRST,
        custom,
        prepare,
        SUBMIT,
        FIRST.replace("_repair_demo", "_custom_result"),
        prepare,
        SUBMIT,
    ]
    with ExitStack() as stack:
        agent = make_agent(stack, tmp_path, commands, arm)
        assert (GUIDE not in agent.config.system_template) == compact
        assert agent.config.system_template.count(CHECK_GUIDE) == 1
        assert "Never add, edit or" in agent.config.system_template
        final = agent.run("Keep the control and support default and custom behavior.")
        assert agent.retried and agent.retry_issue and len(agent.reviews) == 2
        assert agent.reviews[0]["decision"]["status"] == "fail"
        assert "_custom_result = 17" in final["submission"]
        assert agent.paired_summary(final["submission"])["verification_status"] == "pass"


def test_short_budget_guidance_respects_the_current_numbered_export(tmp_path):
    with ExitStack() as stack:
        agent = make_agent(stack, tmp_path, [FIRST, "C_SUBMIT 1"], "BC-Context-Preview")
        agent.config.wall_time_limit_seconds = 105
        final = agent.run(agent.paired_task["problem_statement"])
        report = agent.paired_summary(final["submission"])
        assert report["deadline_shown"] and report["previewed"] == 1
        assert report["verification_status"] != "pass" and not report["cue_shown"]
        assert "_repair_demo" in final["submission"] and agent.n_calls == 2


def test_real_timeout_has_no_verdict_or_baseline_and_only_skips_on_same_snapshot(tmp_path):
    from minisweagent.enhanced.patch.visible_check import check_id

    slow = "python - <<'PY'\nimport time\nimport pydicom\ntime.sleep(5)\nassert pydicom.__version__\nPY"
    commands = [FIRST, slow, "cd /testbed && " + slow, SECOND, slow, "git diff HEAD > patch.txt", SUBMIT]
    with ExitStack() as stack:
        agent = make_agent(stack, tmp_path, commands, "BC-Compact")
        agent.env.config.timeout = 3
        final = agent.run("Keep timeouts separate from failed public checks.")
        key = check_id(slow)
        assert agent.outcomes == {(1, key): "UNAVAILABLE", (2, key): "UNAVAILABLE"}
        assert agent.avoided == 1 and agent.retested == 0 and not agent.checks
        assert agent.paired_summary(final["submission"])["verification_status"] == "unknown"
        observations = [m["extra"] for m in agent.messages if "raw_output" in m.get("extra", {})]
        assert observations[2]["returncode"] == -1
        assert observations[2]["raw_output"] == "Skipped. " + agent.timeout_hint
        assert [n for n, o in enumerate(observations) if o.get("exception_type") == "TimeoutExpired"] == [1, 4]


def test_preview_survives_combined_failure_and_only_exports_a_restored_revision(tmp_path):
    from b_bc import summary
    from minisweagent.enhanced.patch.visible_check import check_id

    combined = INTENT + "\ngit diff HEAD"
    commands = [combined, FIRST, SECOND, "C_SUBMIT 1", "git diff HEAD && C_RESTORE 1", "C_SUBMIT 1"]
    with ExitStack() as stack:
        agent = make_agent(stack, tmp_path, commands, "BC-Preview")
        final = agent.run("Implement the feature and discard the extra edit.")
        report = summary(agent, final["submission"])
        assert report["selected"] == 1 and report["feedback"]["review"]
        assert agent.outcomes[0, check_id(INTENT)] == "FAILED"
        assert agent.outcomes[1, check_id(INTENT)] == "PASSED"
        assert not agent.replayed and not agent.split_count and agent.reviewed
        assert report["improved"] == 1 and "_compatible" not in final["submission"]
        assert "C_SUBMIT 1" in agent._submission_hint() and "patch.txt" not in agent._submission_hint()
        assert agent.n_calls == len(commands)


def test_preview_regression_retry_has_the_live_snapshot_number(tmp_path):
    commands = [CONTROL, FIRST, SECOND, "C_SUBMIT 2", "C_RESTORE 1", "C_SUBMIT 1"]
    with ExitStack() as stack:
        agent = make_agent(stack, tmp_path, commands, "BC-Preview")
        final = agent.run("Do not break the existing API while exposing the feature.")
        assert agent.retried and agent.index == 1
        assert agent.paired_summary(final["submission"])["previewed"] == 1
        assert "_compatible" not in final["submission"] and "_repair_demo" in final["submission"]
        assert agent.reviews[0]["decision"]["status"] == "fail"
