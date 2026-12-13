import json
import os
import sys
from pathlib import Path

import pytest

from minisweagent.enhanced.contracts import PatchCandidate, RepoContext, TestResult as CheckResult
from minisweagent.enhanced.diagnosis.feedback import diagnose
from minisweagent.enhanced.events import EventLog
from minisweagent.enhanced.patch.adaptive import related_tests, stalled_after_rollback
from minisweagent.enhanced.patch.mini_agent import GUIDE, FeedbackOptions, check_status
from minisweagent.enhanced.patch.visible_check import probe_kind, probe_line, replayable_check
from minisweagent.enhanced.patch.validator import PatchError
from minisweagent.exceptions import FormatError, Submitted
from minisweagent.models.test_models import DeterministicModel, make_output
from minisweagent.models.utils.actions_toolcall import parse_toolcall_actions

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "experiments/patch_diagnosis"))
try:
    from mini_c_only import configuration, session
finally:
    sys.path.pop(0)


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
@pytest.mark.parametrize(("restore",), [
    ("C_RESTORE 1",), ("cd /testbed && git diff -- src/marshmallow/schema.py test_example.py && C_RESTORE 1",), ("",),
])
def test_rejected_edits_need_progress_or_an_explicit_recovery(tmp_path: Path, restore: str):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    commands = [
        "echo 'FLAG = 1' >> src/marshmallow/schema.py",
        "echo 'assert True' > test_example.py && git add test_example.py",
        "C_SUBMIT 1",
    ] + ["echo checked"] * 7
    recover = bool(restore)
    if recover:
        commands += ["git status --short"] * 3 + ["git diff -- ../outside.py && C_RESTORE 1", restore, "C_SUBMIT 1"]
    else:
        commands += ["echo checked"] * 2
    model = DeterministicModel(outputs=[make_output("", [{"command": c}], cost=0.001) for c in commands])
    with session(task, tmp_path, configuration(feedback=FeedbackOptions(preview=True)), model) as agent:
        result = agent.run("Add FLAG to the module.")
        assert agent.n_calls == len(commands)
        assert any("C_RESTORE 1 alone" in (m.get("content") or "") for m in agent.messages)
        if recover:
            assert any("Inspection failed. No snapshot was restored." in (m.get("content") or "") for m in agent.messages)
            assert result["exit_status"] == "Submitted" and "+FLAG = 1" in result["submission"]
            assert "test_example.py" not in result["submission"] and agent.blocked_edit is None
        else:
            assert result["exit_status"] == "StalledRejectedEdit" and not result["submission"]
            assert agent.blocked_edit and agent.blocked_edit.progress == 4
    log = list(map(json.loads, (tmp_path / "trace/events.jsonl").read_text().splitlines()))
    assert sum(e["event"] == "export" for e in log) == int(recover)
    assert sum(e["event"] == "agent_restore" for e in log) == int(recover)


def test_b4_config_preserves_feedback_and_limits_when_frozen():
    config = json.loads(json.dumps(configuration()))
    agent = config["agent"]
    assert agent["feedback"] == {
        "test_hints": False, "automatic_checks": True, "diagnostics": True, "filter_probes": True,
        "review": False, "preview": False, "separate_checks": False,
    }
    assert agent["step_limit"] == 250 and agent["cost_limit"] == 0.25
    assert not any(token in GUIDE for token in ("C_CHECK", "C_RESTORE", "C replays"))
    assert config["model"]["model_kwargs"]["seed"] == 7
    assert config["model"]["model_kwargs"]["max_completion_tokens"] == 1536
    config["model"]["model_kwargs"]["seed"] = 17
    assert config == configuration(seed=17)


def test_related_test_ranking_requires_request_and_edit_evidence():
    diff = ("+++ b/lib/parser.py\n@@ -5 +5 @@ def parse_time(text):\n"
            "-    return text\n+    return convert(text, timezone)\n")
    rows = ["tests/test_parser.py:12:def test_parse_time_timezone():",
            "tests/test_parser.py:27:    def test_parse_time_local(self):",
            "tests/test_logs.py:8:def test_timezone():",
            "tests/test_upload.py:3:def test_upload_file():",
            "tests/test_foo.py:7:def test_convert():",
            "tests/test_x.py;foo:9:def test_parse_time_timezone():"]
    listing = "\n".join("a" * 40 + ":" + s for s in reversed(rows))
    assert related_tests("parse_time discards timezone", diff, listing) == [
        "tests/test_parser.py:12 test_parse_time_timezone", "tests/test_parser.py:27 test_parse_time_local",
    ]
    assert not related_tests("Upload a file", diff, listing)
    assert not related_tests("parse_time discards timezone", diff, "")


def test_rollback_window_does_not_penalize_new_progress_or_isolated_errors():
    assert stalled_after_rollback(30, 22, [23, 25, 27, 29])
    assert not stalled_after_rollback(30, 23, [23, 25, 27, 29])
    assert not stalled_after_rollback(30, 22, [22, 25, 27, 29])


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


def test_failure_locations_only_use_the_referenced_inline_source_line():
    check = "python - <<'CODE'\n\nvalue = f(3)\nassert value == 4, value\nCODE"
    assert probe_line(check, 3) == "assert value == 4, value"
    assert probe_line("python -c 'x = 2\nassert x > 3'", 2) == "assert x > 3"
    assert not any(probe_line(check, n) for n in (-1, 0, 4, 27))
    assert not probe_line("python -m pytest tests/test_x.py", 1)


def test_quoted_test_filters_must_still_be_one_executable_test_command():
    cmd = "python -m pytest tests/t.py -k 'foo and (bar or baz)' -q"
    assert replayable_check("cd /testbed && " + cmd) == (cmd, False)
    assert replayable_check(cmd.replace("'", '"'))[0]
    assert all(not replayable_check(command)[0] for command in (
        cmd + " --collect-only", cmd + " --collectonly", cmd + " --co", cmd + " && git diff", cmd + "\ngit diff",
        'pytest tests/t.py -k "$(echo foo)"', 'pytest tests/t.py -k "foo; echo bar"',
        'pytest tests/t.py -k "$VAR"', "pytest tests/t.py -k 'foo' | tail", "pytest -k 'foo'",
    ))


@pytest.mark.parametrize(("cmd", "output", "status"), [
    ("pytest t.py", "1 skipped, 3 deselected in 0.2s", "INCONCLUSIVE"),
    ("pytest t.py", "1 xfailed in 0.2s", "INCONCLUSIVE"),
    ("python -m unittest t.py", "Ran 0 tests in 0.01s\nOK", "INCONCLUSIVE"),
    ("pytest t.py", "2 passed, 1 skipped in 0.2s", "PASSED"),
    ("python -c 'assert True'", "1 skipped", "PASSED"),
])
def test_empty_test_run_cannot_count_as_a_fix(tmp_path: Path, cmd: str, output: str, status: str):
    result = CheckResult("p1", stdout=output, returncode=0)
    diag = diagnose(result, RepoContext("p1", []), "", [], events=EventLog(tmp_path))
    assert check_status(cmd, 0, diag, "FAILED", output) == status


def test_test_selection_errors_do_not_mask_broken_collection(tmp_path: Path):
    output = "SyntaxError: unexpected token in application"
    diag = diagnose(CheckResult("p1", stdout=output, returncode=2), RepoContext("p1", []), "", [],
                    events=EventLog(tmp_path))
    assert check_status("pytest t.py", 2, diag, "PASSED", output) == "FAILED"
    assert check_status("pytest t.py", 2, diag, None, output) == "INCONCLUSIVE"
    assert check_status("pytest t.py", 5, diag, "PASSED", "") == "INCONCLUSIVE"


def test_source_search_is_distinct_from_observing_the_public_api():
    probe = "from pathlib import Path\ntext = Path('module.py').read_text()\nassert 'flag' in text"
    assert probe_kind(f"python - <<'PY'\n{probe}\nPY") == "source_only"
    assert probe_kind(f"python - <<'PY'\n{probe}\nassert f(1) == 2\nPY") == "example"
    assert probe_kind("python -c 'assert 1'") == "trivial"
    assert probe_kind("python -c 'assert isinstance(f(), int)'") == "shape_only"
    assert probe_kind("python -c 'assert data == Path(\"result.txt\").read_text()'") == "example"
    assert probe_kind("python -m pytest -q t.py") == "repository"


def test_patch_validation_is_not_a_reproduction_and_aliases_follow_assignments():
    head = "python - <<'PY'\nfrom pathlib import Path\np = Path('patch.txt')\ntext = p.read_text()\n"
    assert probe_kind(head + "assert text.startswith('diff')\nassert 'tests/' not in text\nPY") == "source_only"
    assert probe_kind(head + "assert '---' in text and '+++' in text\nPY") == "source_only"
    assert probe_kind(head + "text = run_app()\nassert 'ok' in text\nPY") == "example"
    assert probe_kind(head + "assert 'diff' in text and run_app() == 3\nPY") == "example"


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
@pytest.mark.parametrize(("feedback",), [
    (FeedbackOptions(test_hints=True),), (FeedbackOptions(),), (FeedbackOptions(automatic_checks=False),),
    (FeedbackOptions(diagnostics=False),), (FeedbackOptions(False, False, False),),
])
def test_feedback_ablation_preserves_manual_checks_and_submission(tmp_path: Path, feedback: FeedbackOptions):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    path = "src/marshmallow/schema.py"
    commands = [
        "C_CHECK\nimport marshmallow.schema as m\nassert getattr(m, 'FLAG', 0) == 1",
        f"echo 'FLAG = 1  # Schema fields load dump validation' >> {path}",
        "python -c 'import marshmallow as m; assert callable(m.Schema)'",
        f"git diff HEAD -- {path} > patch.txt", "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt",
    ]
    model = DeterministicModel(outputs=[make_output("", [{"command": c}], cost=0.001) for c in commands])
    cfg = configuration(feedback=feedback)
    with session(task, tmp_path, cfg, model) as agent:
        result = agent.run("Check Schema load, dump and validation of unknown fields.")
        assert agent.n_calls == len(commands) and "+FLAG = 1" in result["submission"]
        assert "C replays" not in agent.messages[0]["content"]
        text = "\n".join(m.get("content") or "" for m in agent.messages)
        assert "AssertionError" in text
        assert ("C diagnosis (" in text) == feedback.diagnostics
        assert ("Related tests to read" in text) == feedback.test_hints
        assert ("Recheck exit code 0" in text) == (feedback.automatic_checks and not feedback.diagnostics)
        assert ("This example now passes" in text) == (feedback.automatic_checks and feedback.diagnostics)
        if not feedback.automatic_checks:
            assert "C compares it to the original" not in text
        if not feedback.diagnostics:
            assert "C check " not in text and "Failing location" not in text
    events = [json.loads(s) for s in (tmp_path / "trace/events.jsonl").read_text().splitlines()]
    phases = [e["phase"] for e in events if e["event"] == "visible_check"]
    assert phases == (["register","after_edit","original","native"] if feedback.automatic_checks else ["register","native"])
    assert sum(e["event"] == "feedback_options" for e in events) == 1
    assert sum(e["event"] == "export" for e in events) == 1


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_weak_edit_suggests_real_tests_once_and_empty_rollback_can_stop(tmp_path: Path):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    model = DeterministicModel(outputs=[])
    cfg = configuration(feedback=FeedbackOptions(test_hints=True))
    with session(task, tmp_path, cfg, model) as agent:
        agent.extra_template_vars["task"] = "Check Schema load, dump and validation of unknown fields."
        edit = {"command": "echo '# Schema fields load dump validation unknown' >> src/marshmallow/schema.py"}
        assert "Related tests to read or run unchanged" in agent._action(edit)["output"]
        assert "Related tests to read or run unchanged" not in agent._action(edit)["output"]
        agent.n_calls = 4
        agent._action({"command": "C_RESTORE 0"})
        for n in [5, 7, 9, 11]:
            agent.n_calls = n
            agent.add_messages({"role": "user", "content": "", "extra": {"interrupt_type": "FormatError"}})
        agent.n_calls = 12
        assert agent.step()[0]["extra"] == {"exit_status": "StalledAfterRollback", "submission": ""}
        assert agent.n_calls == 12 and not agent.last_diff
    events = [json.loads(line) for line in (tmp_path / "trace/events.jsonl").read_text().splitlines()]
    names = [e["tests"] for e in events if e["event"] == "related_tests"]
    assert len(names) == 1 and 0 < len(names[0]) <= 2
    assert not any(e["event"] in ("visible_check", "export") for e in events)


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_new_evidence_resets_stall_window_and_an_active_patch_can_still_submit(tmp_path: Path):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    path = "src/marshmallow/__init__.py"
    commands = ["git status --short", f"git diff HEAD -- {path} > patch.txt",
                "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt"]
    model = DeterministicModel(outputs=[make_output("", [{"command": cmd}], cost=0.001) for cmd in commands])
    cfg = configuration(feedback=FeedbackOptions(test_hints=True))
    with session(task, tmp_path, cfg, model) as agent:
        agent.cost = agent.config.cost_limit / 2
        agent._action({"command": f"echo 'FLAG = 1' >> {path}"})
        assert not agent.suggested_tests
        agent._action({"command": "C_RESTORE 0"})
        agent.n_calls = 8
        agent.format_errors = [1, 3, 5, 7]
        agent._action({"command": "C_CHECK\nimport marshmallow as m\nassert callable(m.Schema)"})
        assert agent.progress_call == 8
        agent.step()
        assert agent.n_calls == 9
        agent._action({"command": "C_RESTORE 1"})
        agent.n_calls = 17
        agent.format_errors = [11, 13, 15, 17]
        agent.step()
        assert agent.n_calls == 18 and agent.index == 1
        with pytest.raises(Submitted) as result:
            agent.step()
        assert "+FLAG = 1" in result.value.messages[-1]["extra"]["submission"]


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_two_examples_survive_edits_and_source_inspection_does_not_replace_them(tmp_path: Path):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    path = "src/marshmallow/__init__.py"
    commands = [
        "C_CHECK\nimport marshmallow as m\nassert getattr(m, 'FIRST', 0) == 1",
        "python -c 'import marshmallow as m; assert getattr(m, \"SECOND\", 0) == 2'",
        "python -c 'from marshmallow import Schema; assert callable(Schema)'",
        f"echo 'SECOND = 2' >> {path}",
        f"C_CHECK\nfrom pathlib import Path\nassert 'SECOND' in Path('{path}').read_text()",
        f"echo 'FIRST = 1' >> {path}", f"git diff HEAD -- {path} > patch.txt",
        "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt",
    ]
    model = DeterministicModel(outputs=[make_output("", [{"command": cmd}], cost=0.001) for cmd in commands])
    with session(task, tmp_path, configuration(), model) as agent:
        info = agent.run("Provide both constants and preserve the constructor.")
    events = [json.loads(line) for line in (tmp_path / "trace/events.jsonl").read_text().splitlines()]
    feedback = [e for e in events if e["event"] == "edit_feedback"]
    assert [e["reason"] for e in feedback] == ["failed", "example_passed"]
    assert feedback[0]["checks"] == {"reproduction": "FAILED", "variant": "PASSED", "regression": "PASSED"}
    assert list(feedback[1]["checks"].values()) == ["PASSED"] * 3
    assert [e["kind"] for e in events if e["event"] == "limited_check"] == ["source_only"]
    assert [(e["snapshot"], e["remaining"]) for e in events if e["event"] == "conflicting_checks"] == [(1, 1)]
    assert sum(e["event"] == "counterexample_request" for e in events) == 1
    assert sum("try to break it" in (m.get("content") or "") for m in agent.messages) == 1
    assert info["exit_status"] == "Submitted" and agent.n_calls == len(commands)


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_repeated_noop_suggests_the_checked_candidate_without_auto_restore(tmp_path: Path):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    path = "src/marshmallow/__init__.py"
    commands = [
        "C_CHECK\nimport marshmallow as m\nassert callable(m.Schema)",
        "C_CHECK\nimport marshmallow as m\nassert getattr(m, 'FLAG', 0) == 1",
        f"echo 'FLAG = 1' >> {path}", f"echo 'Schema = None' >> {path}",
        "C_RESTORE 0", "git status --short", "git status --short", "C_RESTORE 1",
        f"git diff HEAD -- {path} > patch.txt", "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt",
    ]
    model = DeterministicModel(outputs=[make_output("", [{"command": cmd}], cost=0.001) for cmd in commands])
    with session(task, tmp_path, configuration(), model) as agent:
        info = agent.run("Preserve the public constructor and define FLAG.")
    events = [json.loads(line) for line in (tmp_path / "trace/events.jsonl").read_text().splitlines()]
    hints = [e for e in events if e["event"] == "candidate_hint"]
    assert [(h["call"], h["candidate"], h["improved"], h["preserved"]) for h in hints] == [(7, 1, 1, 1)]
    assert [e["call"] for e in events if e["event"] == "agent_restore"] == [5, 8]
    assert "+FLAG = 1" in info["submission"] and "+Schema = None" not in info["submission"]
    assert agent.n_calls == len(commands)


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_regression_feedback_reaches_the_agent_before_restore_and_submission(tmp_path: Path):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    path = "src/marshmallow/__init__.py"
    assertion = "from marshmallow import Schema\nassert callable(Schema)"
    submit = "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt"
    commands = [
        "C_CHECK\n" + assertion, "C_CHECK\nprint(1)", f"echo 'Schema = None' >> {path}",
        "C_RESTORE 0",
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
    assert len({e["check"] for e in checks}) == 1 and not any(e["event"] == "submission_review" for e in events)
    assert [(e["call"], e["reason"]) for e in events if e["event"] == "edit_feedback"] == [
        (3, "regression"), (7, "unverified"),
    ]
    failure = next(m["content"] for m in agent.messages if "Regression. Inspect" in m.get("content", ""))
    assert "assert callable(Schema)" in failure and "+Schema = None" in failure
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
@pytest.mark.parametrize(("limit",), [(8,), (4,)])
def test_unfixed_public_reproduction_is_reported_without_stranding_a_submission(tmp_path: Path, limit: int):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    path = "src/marshmallow/__init__.py"
    submit = "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt"
    check = ("# C_CHECK\npython - <<'PY'\nfrom marshmallow import Schema, fields\n"
             "class Event(Schema):\n    times = fields.List(fields.DateTime())\nassert isinstance(Event(), Schema)\nPY")
    commands = [check, f"echo '# candidate comment' >> {path}", f"git diff HEAD -- {path} > patch.txt", submit]
    model = DeterministicModel(outputs=[make_output("", [{"command": cmd}], cost=0.001) for cmd in commands])
    config = configuration()
    config["agent"]["step_limit"] = limit
    with session(task, tmp_path, config, model) as agent:
        info = agent.run("Allow a DateTime field inside a List when constructing the schema.")
    events = [json.loads(line) for line in (tmp_path / "trace/events.jsonl").read_text().splitlines()]
    assert [(e["call"], e["reason"]) for e in events if e["event"] == "edit_feedback"] == [(2, "failed")]
    assert not any(e["event"] == "submission_review" for e in events)
    diagnosis = [e for e in events if e["event"] == "diagnosis"][-1]
    assert diagnosis["error_type"] == "AttributeError" and diagnosis["regression_status"] == "pre_existing"
    assert diagnosis["hypothesis"] == "unknown" and "fields.py" in diagnosis["suggestion"]
    assert info["exit_status"] == "Submitted" and agent.n_calls == len(commands)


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
    assert [e["status"] for e in checks] == ["INCONCLUSIVE", "FAILED", "PASSED", "PASSED", "PASSED"]
    assert [e["check"] for e in checks[3:]] == [e["check"] for e in checks[1:3]]
    assert [e["baseline"] for e in checks[3:]] == ["FAILED", "PASSED"]
    assert info["exit_status"] == "Submitted" and agent.n_calls == len(commands)


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_fixed_example_cannot_mask_a_regression_and_corrected_edit_checks_both(tmp_path: Path):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    path = "src/marshmallow/__init__.py"
    commands = [
        "C_CHECK\nimport marshmallow as m\nassert callable(m.Schema)",
        "C_CHECK\nimport marshmallow as m\nassert getattr(m, 'FLAG', 0) == 1",
        f"echo 'FLAG = 1; Schema = None' >> {path}",
        f"sed -i 's/FLAG = 1; Schema = None/FLAG = 1/' {path}",
        f"git diff HEAD -- {path} > patch.txt", "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt",
    ]
    model = DeterministicModel(outputs=[make_output("", [{"command": cmd}], cost=0.001) for cmd in commands])
    with session(task, tmp_path, configuration(), model) as agent:
        info = agent.run("Define a constant without breaking the public constructor.")
    events = [json.loads(line) for line in (tmp_path / "trace/events.jsonl").read_text().splitlines()]
    feedback = [e for e in events if e["event"] == "edit_feedback"]
    assert [e["reason"] for e in feedback] == ["regression", "example_passed"]
    assert feedback[0]["checks"] == {"regression": "FAILED", "reproduction": "PASSED"}
    assert feedback[1]["checks"] == {"regression": "PASSED", "reproduction": "PASSED"}
    assert agent.n_calls == len(commands) and agent.tools == len(commands)
    assert "+FLAG = 1" in info["submission"] and "Schema = None" not in info["submission"]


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
        hint = agent.messages[-1]["content"]
        assert "C_RESTORE 1" in hint and "+PUBLIC_FLAG = 1" in hint and "patch.txt" not in hint
        assert agent.n_calls == 0 and agent.tools == 2
    events = [json.loads(line) for line in (tmp_path / "trace/events.jsonl").read_text().splitlines()]
    assert [e["snapshot"] for e in events if e["event"] == "format_guidance"] == [0, 1, 0]
    assert not any(e["event"] == "export" for e in events)


@pytest.mark.skipif(os.getenv("MSWEA_HYBRID_DOCKER_TESTS") != "1", reason="uses a cached development image")
def test_unverified_edit_gets_early_guidance_and_submission_is_terminal(tmp_path: Path):
    task = {"instance_id": "marshmallow-code__marshmallow-1359",
            "base_commit": "b40a0f4e33823e6d0f341f7e8684e359a99060d1"}
    path = "src/marshmallow/__init__.py"
    submit = "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt"
    actions = [
        [f"echo 'PUBLIC_FLAG = 1' >> {path}"], ["python -c 'import marshmallow as m; assert m.PUBLIC_FLAG == 1'"],
        [f"git diff HEAD -- {path} > patch.txt"], [submit, submit],
    ]
    model = DeterministicModel(outputs=[make_output("", [{"command": c} for c in step], cost=0.001) for step in actions])
    with session(task, tmp_path, configuration(), model) as agent:
        info = agent.run("Define PUBLIC_FLAG.")
    events = [json.loads(line) for line in (tmp_path / "trace/events.jsonl").read_text().splitlines()]
    assert [(e["call"], e["reason"]) for e in events if e["event"] == "edit_feedback"] == [(1, "unverified")]
    assert not any(e["event"] == "submission_review" for e in events)
    assert sum(e["event"] == "export" for e in events) == 1 and agent.tools == len(actions)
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
    ]
    model = DeterministicModel(outputs=[make_output("", [{"command": cmd}], cost=0.001) for cmd in commands])
    with session(task, tmp_path, configuration(), model) as agent:
        result = agent.run("Add a constant.")
        assert result["exit_status"] == "Submitted"
        assert "+FLAG = 1" in result["submission"] and "+FLAG = 2" not in result["submission"]
        assert agent.n_calls == len(commands) and agent.history[0].plan.steps == plan["steps"]
        assert agent.rejected == 1 and agent.diagnoses >= 1
        assert any("Same failing location as before" in m.get("content", "") for m in agent.messages)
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
