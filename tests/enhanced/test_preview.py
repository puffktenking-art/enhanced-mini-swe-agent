import json
import os
from pathlib import Path

import pytest

from experiments.patch_diagnosis.mini_c_only import configuration, session
from minisweagent.enhanced.patch.mini_agent import FeedbackOptions
from minisweagent.enhanced.patch.preview import (
    NATIVE_COMMAND, PREVIEW_LIMIT, Preview, empty_inspection, preview_template, restore_request, submit_request,
)
from minisweagent.enhanced.patch.validator import PatchError
from minisweagent.exceptions import Submitted
from minisweagent.models.test_models import DeterministicModel, DeterministicToolcallModel, make_output


def test_instruction_change_keeps_the_issue_and_custom_templates_intact():
    original = configuration()["agent"]["instance_template"]
    updated = preview_template(original)
    assert updated.startswith(original.partition("\n## Submission\n")[0])
    assert NATIVE_COMMAND in original and NATIVE_COMMAND not in updated
    assert "C_SUBMIT" in updated and "C_SUBMIT" not in original
    for custom in ("{{task}}", original + "Use the course submission protocol."):
        assert preview_template(custom) == custom


def test_preview_is_exact_and_requires_a_later_turn_with_the_current_snapshot():
    state = Preview()
    assert not state.permits(0, 0, 1)
    assert state.show(1, 1, "line\n").endswith("line\n")
    assert not state.permits(1, 1, 1)
    assert not state.permits(1, 2, 2) and not state.permits(0, 1, 2)
    assert not state.show(1, 2, "line\n")
    assert state.permits(1, 1, 2)
    assert NATIVE_COMMAND in state.show(2, 3, "a" * (PREVIEW_LIMIT + 1))
    assert not state.permits(1, 2, 4) and not state.permits(2, 2, 4)
    assert not state.show(0, 4, "")
    assert not state.permits(0, 0, 5)


def test_restore_directive_accepts_only_an_explicit_request_after_safe_inspection():
    assert restore_request("C_RESTORE 0") == (0, "")
    assert restore_request("cd '/testbed'\nC_RESTORE 12") == (12, "")
    prefix = "git diff HEAD -- pkg/source.py tests/test_source.py"
    assert restore_request(f"cd /testbed && {prefix} && C_RESTORE 7") == (7, prefix)
    for command in ("echo C_RESTORE 1", "C_RESTORE 1 && C_SUBMIT 1", "git diff --output=save && C_RESTORE 1",
                    "git diff && echo x && C_RESTORE 1", "cd /elsewhere && C_RESTORE 2", "C_RESTORE -1",
                    "git diff\n&& C_RESTORE 1", "git diff -- $(pwd) && C_RESTORE 1", "&& C_RESTORE 1"):
        assert restore_request(command) is None


def test_agent_directive_is_not_passed_to_the_shell_in_a_batch():
    for command in ("C_SUBMIT 17", "cd /testbed && C_SUBMIT 17", "cd '/testbed'\nC_SUBMIT 17"):
        assert submit_request([{"command": command}]) == (17, "")
    for prefix in ("git diff -- x.py", "git diff HEAD -- a/b.py helpers/file-1.py", "git diff"):
        assert submit_request([{"command": f"cd /testbed && {prefix} && C_SUBMIT 17"}]) == (17, prefix)
    python = "python - <<'PY'\nassert len('A') == 1\nPY"
    assert submit_request([{"command": python + "\nC_SUBMIT 17"}]) == (17, python)
    for command in ("git diff -- $(whoami) && C_SUBMIT 17", "C_SUBMIT 17; echo after",
                    "git diff --output=foo && C_SUBMIT 17", "git diff | head && C_SUBMIT 17",
                    "echo x >> a.py && C_SUBMIT 17", python + "\necho hi\nC_SUBMIT 17",
                    "git diff\n&& C_SUBMIT 17", "git diff -- x.py || C_SUBMIT 17", "git diff -- x.py && C_SUBMIT 17 && true",
                    "git diff HEAD\nC_SUBMIT 17", "C_SUBMIT"):
        with pytest.raises(PatchError, match="No commands ran"):
            submit_request([{"command": command}])
    assert submit_request([{"command": "echo 'C_SUBMIT 17'"}]) is None
    assert submit_request([{"command": "grep C_SUBMIT x.py"}]) is None


TASK = {"instance_id": "marshmallow-code__marshmallow-1359",
        "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
EDIT = "echo 'FEATURE = 1' >> src/marshmallow/__init__.py"


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_preview_survives_a_check_but_does_not_submit_without_a_separate_action(tmp_path: Path):
    commands = [[EDIT, "C_SUBMIT 1"], [EDIT], ["C_SUBMIT 2"],
                ["python -c 'import marshmallow as m; assert m.FEATURE == 1'"], ["cd /testbed && C_SUBMIT 1"]]
    outputs = [make_output("", [{"command": c, "tool_call_id": f"call_{i}_{j}"} for j, c in enumerate(batch)],
                           cost=0.001) for i, batch in enumerate(commands)]
    model = DeterministicToolcallModel(outputs=outputs)
    with session(TASK, tmp_path, configuration(feedback=FeedbackOptions(preview=True)), model) as agent:
        result = agent.run("Add a development flag.")
        assert agent.n_calls == 5 and result["exit_status"] == "Submitted"
        assert result["submission"].count("+FEATURE = 1") == 1 and result["submission"] == agent.saved[1][0]
        assert sum("C preview 1." in m["content"] for m in agent.messages if m["role"] == "tool") == 1
        assert any("No commands ran." in m["content"] for m in agent.messages if m["role"] == "tool")
        assert agent.rejected == 1
    events = [json.loads(line) for line in (tmp_path / "trace/events.jsonl").read_text().splitlines()]
    assert [(e["event"], e["call"]) for e in events if e["event"] in ("patch_preview", "preview_submission")] == [
        ("patch_preview", 2), ("preview_submission", 5)]
    assert sum(e["event"] == "export" for e in events) == 1


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_changed_checkout_is_never_submitted_using_the_old_preview(tmp_path: Path):
    outputs = [make_output("", [{"command": c}], cost=0.001)
               for c in [EDIT, "C_SUBMIT 1", "git diff HEAD", "C_SUBMIT 1", "C_SUBMIT 2"]]
    with session(TASK, tmp_path, configuration(feedback=FeedbackOptions(preview=True)),
                 DeterministicModel(outputs=outputs)) as agent:
        agent.step()
        agent.env.execute({"command": "echo 'NEW_VALUE = 3' >> src/marshmallow/__init__.py"})
        assert "Working tree changed" in agent.step()[0]["content"]
        assert "C preview 2." in agent.step()[0]["content"]
        assert "current preview" in agent.step()[0]["content"]
        with pytest.raises(Submitted) as end:
            agent.step()
        assert "+NEW_VALUE = 3" in end.value.messages[0]["extra"]["submission"]


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_combined_check_returns_failures_and_requires_review_before_an_explicit_submission(tmp_path: Path):
    check = "python - <<'PY'\nimport marshmallow as m\nassert m.FEATURE == 2\nPY\nC_SUBMIT 1"
    commands = [EDIT, check, check.replace("== 2", "== 1"),
                "cd /testbed && git diff -- src/marshmallow/__init__.py && C_SUBMIT 1"]
    model = DeterministicModel(outputs=[make_output("", [{"command": c}], cost=0.001) for c in commands])
    with session(TASK, tmp_path, configuration(feedback=FeedbackOptions(preview=True, review=True)), model) as agent:
        assert "C preview 1." in agent.step()[0]["content"]
        failed = agent.step()[0]["content"]
        assert "FAILED" in failed and "Check only" in failed
        passed = agent.step()[0]["content"]
        assert "PASSED" in passed and "Check only" in passed
        with pytest.raises(Submitted) as result:
            agent.step()
        assert result.value.messages[0]["extra"]["submission"] == agent.saved[1][0]
    events = [json.loads(line) for line in (tmp_path / "trace/events.jsonl").read_text().splitlines()]
    assert [e["code"] for e in events if e["event"] == "submission_check"] == [1, 0]
    assert [e["code"] for e in events if e["event"] == "submission_inspection"] == [0]
    assert sum(e["event"] == "export" for e in events) == 1


def test_only_empty_diff_or_status_inspections_count_towards_a_stall():
    empty = {"returncode": 0, "output": ""}
    inspection = "cd /testbed && git diff HEAD -- lib/api.py && git status --short"
    assert empty_inspection(inspection, empty)
    assert not empty_inspection(inspection, empty | {"output": " M lib/api.py"})
    assert not empty_inspection(inspection, empty | {"returncode": 1})
    for other in ("git diff && pytest", "grep -E 'preview|C_SUBMIT|diff' file", "git diff > patch.txt"):
        assert not empty_inspection(other, empty)
        assert submit_request([{"command": other}]) is None
    preview = Preview()
    for i in range(1, 8):
        assert "no preview 0" in preview.missing(i)
        preview.missing(i)
        assert not preview.stalled(i)
    preview.missing(9)
    assert preview.idle_steps == 1
    for i in range(10, 17):
        preview.missing(i)
    assert preview.stalled(16) and not preview.stalled(17)


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_pre_edit_loop_stops_without_submitting_or_querying_a_ninth_time(tmp_path: Path):
    commands = ["C_SUBMIT 0", "git diff && C_SUBMIT 0", "git status --short", "git diff HEAD"] * 2
    model = DeterministicModel(outputs=[make_output("", [{"command": c}], cost=0.001) for c in commands])
    with session(TASK, tmp_path, configuration(feedback=FeedbackOptions(preview=True)), model) as agent:
        result = agent.run("Update production behavior.")
        assert result == {"exit_status": "StalledBeforeEdit", "submission": ""}
        assert agent.n_calls == 8 and agent.index == 0
        assert any("no preview 0" in message["content"] for message in agent.messages)
    events = [json.loads(line) for line in (tmp_path / "trace/events.jsonl").read_text().splitlines()]
    assert not any(e["event"] in {"export", "proposal", "preview_submission"} for e in events)


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_reading_source_breaks_the_streak_and_an_edit_can_still_be_submitted(tmp_path: Path):
    commands = ["git diff"] * 7 + ["head -n 1 src/marshmallow/__init__.py"] + ["git diff"] * 3
    commands += [EDIT, "git status --short", "C_SUBMIT 1"]
    model = DeterministicModel(outputs=[make_output("", [{"command": c}], cost=0.001) for c in commands])
    with session(TASK, tmp_path, configuration(feedback=FeedbackOptions(preview=True)), model) as agent:
        result = agent.run("Add a development flag.")
        assert result["exit_status"] == "Submitted" and "+FEATURE = 1" in result["submission"]
        assert agent.n_calls == len(commands)
