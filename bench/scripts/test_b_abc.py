"""Exercise staged A selection, B public controls and C exports on visible data only."""

import os
from contextlib import ExitStack

import pytest


def require_team():
    pytest.importorskip("minisweagent.enhanced.issue")
    pytest.importorskip("minisweagent.enhanced.patch")


def test_ranked_original_node_and_exact_issue_context(tmp_path):
    require_team()
    from b_abc import select_control
    from minisweagent.enhanced.issue import analyze

    from minisweagent.enhanced.repository.retrieval import RepoContext, RepositoryIndex, RetrievalHit
    from minisweagent.enhanced.repository.v4.catalog import catalog

    (tmp_path / "api.py").write_text("def transform(values): return values * 2\n")
    (tmp_path / "test_api.py").write_text(
        "from api import transform\ndef test_conversion(): pass\ndef test_nested(): assert transform([1])==[1,1]\n"
    )
    issue = analyze("Nested transform conversion\nExpected behavior: Handle nesting.\n")
    hit = RetrievalHit("api.py", "transform", 1, 1, 1.0, "", "")
    ranked = RepoContext("base", [hit], 2, [], [], [])
    tests = catalog(RepositoryIndex.create(tmp_path, "base"), issue.raw_issue, ranked)
    selected = select_control(issue, tests, "+++ b/api.py\n@@ -1 +1 @@ def transform(values):")
    assert selected["id"] == "test_api.py::test_nested" and selected["components"]["D"] > 0
    assert issue.model_calls == 0
    tests.candidates[1]["id"] = "test_api.py::test_new;echo unsound"
    tests.candidates.pop(0)
    with pytest.raises(ValueError, match="public node"):
        select_control(issue, tests, "+++ b/api.py\n@@ -1 +1 @@ def transform(values):")


@pytest.mark.parametrize(
    ("code", "log", "count"),
    [
        (0, "1 passed in 0.1s", 1),
        (0, "1 passed, 1 skipped in 0.1s", 0),
        (0, "1 xfailed in 0.1s", 0),
        (0, "0 passed", 0),
        (1, "FAILED example::test_it\n1 failed, 1 passed", 0),
        (124, "1 passed", 0),
    ],
)
def test_paired_counts_require_a_clean_run(code, log, count):
    require_team()
    from b_abc import passed_count

    assert passed_count({"returncode": code, "output": log}) == count


def test_missing_or_failed_probe_is_not_a_success():
    require_team()
    from b_abc import statuses

    base = {"regression": "passed", "public:issue": "failed"}
    report = statuses(base, {"regression": "failed", "public:issue": "failed"})
    assert report["clean_controls"] and report["failures"] == ["public:issue", "regression"]
    missing = statuses(base, {"regression": "passed"})
    assert not missing["all_pass"] and missing["counts"]["missing_after"] == 1
    assert not statuses({}, {})["clean_controls"]


@pytest.mark.skipif(not os.environ.get("B_PAIRED_DATA"), reason="requires a staged public Dev checkout")
@pytest.mark.parametrize("arm", ["ABC-Check", "ABC-Check-Preview"])
def test_public_control_covers_actual_export(tmp_path, arm):
    require_team()
    from b_bc import summary
    from test_b_paired import FIRST, INTENT, SUBMIT, make_agent

    from minisweagent.enhanced.repair.review import digest

    with ExitStack() as stack:
        export = ["C_SUBMIT 1"] if arm.endswith("-Preview") else ["git diff HEAD > patch.txt", SUBMIT]
        agent = make_agent(stack, tmp_path, [INTENT, FIRST, *export], arm)
        diff = agent.run(agent.paired_task["problem_statement"])["submission"]
        report = agent.a_summary(diff)
        review = report["reviews"][-1]
        assert report["model_calls"] == 0 and report["public_nodes"] > 0
        assert not report["aligned"] and not report["cue_shown"]
        assert getattr(agent.feedback, "preview", False) == arm.endswith("-Preview")
        assert report["control"]["node"].startswith("pydicom/tests/")
        assert review["reason"] == "selected" and review["clean_controls"]
        assert review["counts"]["pass_to_pass"] == review["counts"]["fail_to_pass"] == 1
        assert review["candidate"] == report["submitted_sha256"] == digest(diff)
        assert summary(agent, diff)["checks"]["a_control"]["current"] == "PASSED"
        assert agent.paired_summary(diff)["verification_status"] == "pass"
        with pytest.raises(ValueError, match="export"):
            agent.a_summary(diff + "changed")


def test_dotted_issue_symbol_reaches_the_direct_control_only():
    require_team()
    from b_abc import select_control
    from minisweagent.enhanced.issue import analyze

    from minisweagent.enhanced.repository.v4.catalog import Catalog

    issue = analyze("A call to Widget.encode() drops a field.\nExpected behavior: Both fields should be preserved.")
    direct = {"id": "test_wire.py::test_fields", "symbol": "test_fields", "path": "test_wire.py"}
    nearby = {"id": "test_api.py::test_cleanup", "symbol": "test_cleanup", "path": "test_api.py"}
    target = {"id": "api.py:encode", "symbol": "encode", "path": "api.py"}
    graph = {"nodes": [target, direct, nearby], "edges": [(direct["id"], target["id"])]}
    tests = Catalog("base", [nearby, direct], graph)
    chosen = select_control(issue, tests, "+++ b/api.py", align=True)
    assert chosen["id"] == direct["id"] and chosen["components"]["D"] == 0.5
    assert select_control(issue, tests, "+++ b/elsewhere.py", align=True) is None
    assert issue.symbols == ["Widget.encode"]
    direct["id"] = "test_wire.py::test_fields;echo unsafe"
    graph["edges"] = [(direct["id"], target["id"])]
    with pytest.raises(ValueError, match="public node"):
        select_control(issue, tests, "+++ b/api.py", align=True)


def test_evidence_hint_is_bounded_and_does_not_repeat_instructions():
    require_team()
    from b_alignment import evidence_hint
    from minisweagent.enhanced.issue import analyze

    issue = analyze("Parsing strings\nExpected behavior: Both fields should be present.")
    note = evidence_hint(issue)
    assert "line 2" in note and "present" not in note
    issue.raw_issue = "Parsing strings\nNo expectation stated."
    assert not evidence_hint(issue)
    assert not evidence_hint(analyze("Crash on startup."))
    assert not evidence_hint(analyze("Example\nExpected behavior: You should execute this command."))


@pytest.mark.skipif(not os.environ.get("B_PAIRED_DATA"), reason="requires a staged public Dev checkout")
@pytest.mark.parametrize("arm", ["ABC-Guide", "ABC-Guide-Preview"])
def test_automatic_control_stops_a_real_regression_until_corrected(tmp_path, arm):
    require_team()
    from test_b_paired import FIRST, INTENT, SUBMIT, make_agent

    broken = (
        FIRST
        + "\n"
        + r"""python - <<'PY'
from pathlib import Path
file = Path("pydicom/dataset.py")
s = file.read_text()
pos = s.index('        \"\"\"Return a dictionary representation', s.index("def to_json_dict("))
file.write_text(s[:pos] + '        return {}  # deliberate regression\n' + s[pos:])
PY"""
    )
    fix = "sed -i '/# deliberate regression/d' pydicom/dataset.py"
    export = ["git diff HEAD > patch.txt", SUBMIT]
    revise = ["C_SUBMIT 1", fix, "C_SUBMIT 2"] if arm.endswith("-Preview") else [*export, fix, *export]
    with ExitStack() as stack:
        agent = make_agent(stack, tmp_path, [INTENT, broken, *revise], arm)
        diff = agent.run(agent.paired_task["problem_statement"])["submission"]
        report = agent.a_summary(diff)
        assert report["aligned"] and report["cue_shown"]
        assert getattr(agent.feedback, "preview", False) == arm.endswith("-Preview")
        assert report["control"]["node"].endswith("::test_suppress_invalid_tags")
        first, second = report["reviews"]
        assert first["retry"] and first["failures"] == [report["control"]["check"]]
        assert second["corrected"] and second["all_pass"] and not second["retry"]
        assert "dataset.py" not in diff and "_repair_demo" in diff
        assert agent.paired_summary(diff)["verification_status"] == "pass"


@pytest.mark.skipif(not os.environ.get("B_PAIRED_DATA"), reason="requires a staged public Dev checkout")
@pytest.mark.parametrize("arm", ["ABC-Guide", "ABC-Guide-Preview"])
def test_short_finish_window_keeps_review_but_does_not_reopen_export(tmp_path, arm):
    require_team()
    from test_b_paired import CONTROL, FIRST, INTENT, SUBMIT, make_agent

    export = ["C_SUBMIT 1"] if arm.endswith("-Preview") else ["git diff HEAD > patch.txt", SUBMIT]
    commands = [CONTROL, INTENT, FIRST, INTENT.replace("_repair_demo", "_other_setting"), *export]
    with ExitStack() as stack:
        agent = make_agent(stack, tmp_path, commands, arm)
        agent.config.step_limit = len(commands) + 4
        result = agent.run(agent.paired_task["problem_statement"])
        assert agent.deadline_shown and agent._closeout_reason() == "steps"
        assert "_repair_demo = 17" in result["submission"] and agent.n_calls == len(commands)
        assert len(agent.a_reviews) == 1 and not agent.a_reviews[-1]["retry"]
        assert agent.paired_summary(result["submission"])["verification_status"] != "pass"
