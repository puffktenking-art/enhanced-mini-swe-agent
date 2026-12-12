"""Integration tests use the same real two-container C vault as a paid run."""

import os
from contextlib import ExitStack
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("B_PAIRED_DATA") is None, reason="requires a staged C checkout and cached dev data"
)


def make_agent(stack: ExitStack, tmp_path: Path, commands: list[str]):
    from b_runtime import image_for, public_task, workspace
    from b_trial import agent_for

    from minisweagent.config import get_config_from_spec
    from minisweagent.models.test_models import DeterministicModel, make_output
    from minisweagent.run.benchmarks.swebench import DEFAULT_CONFIG_FILE

    data = Path(os.environ["B_PAIRED_DATA"])
    task = public_task(data, "pydicom__pydicom-1694")
    pin = image_for(task)
    env = stack.enter_context(workspace(task, pin))
    model = DeterministicModel(outputs=[make_output("", [{"command": c}], 0) for c in commands])
    return agent_for(
        stack, env, model, task, get_config_from_spec(DEFAULT_CONFIG_FILE), data, tmp_path, "BC-Paired", pin
    )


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
