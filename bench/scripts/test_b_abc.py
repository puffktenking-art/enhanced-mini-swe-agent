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
def test_public_control_covers_actual_export(tmp_path):
    require_team()
    from b_bc import summary
    from test_b_paired import FIRST, INTENT, SUBMIT, make_agent

    from minisweagent.enhanced.repair.review import digest

    with ExitStack() as stack:
        agent = make_agent(stack, tmp_path, [INTENT, FIRST, "git diff HEAD > patch.txt", SUBMIT], "ABC-Check")
        diff = agent.run(agent.paired_task["problem_statement"])["submission"]
        report = agent.a_summary(diff)
        review = report["reviews"][-1]
        assert report["model_calls"] == 0 and report["public_nodes"] > 0
        assert report["control"]["node"].startswith("pydicom/tests/")
        assert review["reason"] == "selected" and review["clean_controls"]
        assert review["counts"]["pass_to_pass"] == review["counts"]["fail_to_pass"] == 1
        assert review["candidate"] == report["submitted_sha256"] == digest(diff)
        assert summary(agent, diff)["checks"]["a_control"]["current"] == "PASSED"
        assert agent.paired_summary(diff)["verification_status"] == "pass"
        with pytest.raises(ValueError, match="export"):
            agent.a_summary(diff + "changed")
