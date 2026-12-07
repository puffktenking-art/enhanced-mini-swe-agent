import json

import pytest

from minisweagent.enhanced.task_agent import TaskAgent
from minisweagent.enhanced.testing import summarize_feedback
from minisweagent.environments.local import LocalEnvironment
from minisweagent.models.test_models import DeterministicModel, make_output


def test_feedback_prioritizes_regression_and_tracks_missing_evidence():
    before = {
        "tests": {
            "regression": {"status": "passed"},
            "timeout": {"status": "passed"},
            "missing": {"status": "passed"},
            "fixed": {"status": "failed"},
        }
    }
    after = {
        "revision": "candidate",
        "tests": {
            "fixed": {"status": "passed"},
            "regression": {"status": "failed", "diagnostic": "AssertionError: " + "x" * 400},
            "timeout": {"status": "timeout"},
        },
    }
    feedback = summarize_feedback(before, after, issue_reproduction={"after": "completed", "after_no_crash": True})
    assert feedback["visible_test_counts"] == {
        "fail_to_pass": 1,
        "pass_to_pass": 0,
        "pass_to_fail": 1,
        "fail_to_fail": 0,
        "inconclusive": 1,
        "missing_before": 0,
        "missing_after": 1,
    }
    assert not feedback["all_paired_visible_tests_passed_after"]
    assert feedback["issue_reproduction"]["after_assertions_passed"] is None
    assert feedback["omitted_details"] == 1
    regression, missing, timeout = feedback["test_details"]
    assert (regression["test"], regression["transition"]) == ("regression", "pass_to_fail")
    assert len(regression["candidate_diagnostic"]) == 160 and regression["candidate_diagnostic"].endswith("…")
    assert (missing["after"], timeout["after"]) == ("missing", "timeout")
    assert not summarize_feedback({"tests": {}}, {"tests": {}})["all_paired_visible_tests_passed_after"]


@pytest.mark.parametrize(("enabled",), [(False,), (True,)])  # noqa: PT006
def test_controller_feedback_is_in_next_query_and_trajectory(tmp_path, enabled):
    feedback = summarize_feedback(
        {"tests": {"normalization": {"status": "passed"}}},
        {
            "revision": "candidate-1",
            "tests": {"normalization": {"status": "failed", "diagnostic": "assert '' == 'ok'"}},
        },
    )

    class RecordingModel(DeterministicModel):
        def query(self, messages: list[dict[str, str]], **kwargs) -> dict:
            self.last_input = list(messages)
            return super().query(messages, **kwargs)

    class ControllerAgent(TaskAgent):
        def step(self) -> list[dict]:
            observations = super().step()
            if self.n_calls == 1:
                self.add_visible_test_feedback(feedback)
            return observations

    model = RecordingModel(
        outputs=[
            make_output("candidate", [{"command": "echo candidate"}]),
            make_output("done", [{"command": "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"}]),
        ]
    )
    trajectory = tmp_path / "run.json"
    agent = ControllerAgent(
        model,
        LocalEnvironment(cwd=str(tmp_path)),
        instance_template="{{ task }}",
        system_template="Repair.",
        visible_test_feedback=enabled,
        step_limit=2,
        output_path=trajectory,
    )
    assert agent.run("Expected: normalize plain text.")["exit_status"] == "Submitted"
    recorded = json.loads(trajectory.read_text())
    assert recorded["info"]["model_stats"]["api_calls"] == 2
    for messages in (model.last_input, recorded["messages"]):
        observations = [
            message for message in messages if message.get("extra", {}).get("source") == "member_a_visible_tests"
        ]
        assert len(observations) == int(enabled)
        if enabled:
            assert json.loads(observations[0]["content"].split("\n", 1)[1]) == feedback
