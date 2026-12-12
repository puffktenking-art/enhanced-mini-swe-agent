from textwrap import dedent

import pytest

from minisweagent.enhanced.issue import analyze
from minisweagent.enhanced.testing import select
from minisweagent.enhanced.testing.issue_probe import compare_notes, diagnostics, plan_notes_probe

ISSUE = dedent('''\
    Punctuation-only `--notes` entries
    ### Bug description
    ```python
    # YES: yes
    # ???: no
    ```
    ### Command used
    ```sh
    pylint test.py --notes="YES,???"
    ```
    ### Pylint output
    ```
    test.py:1:1: W0511: YES: yes (fixme)
    ```
    ### Expected behavior
    ```
    test.py:1:1: W0511: YES: yes (fixme)
    test.py:2:1: W0511: ???: no (fixme)
    ```
    ### Pylint version
    ```
    pylint 2.12.2
    RuntimeError: build label
    ```
''')


def test_report_sections_keep_exact_line_evidence():
    issue = analyze(ISSUE)
    assert "YES" in issue.actual and "???" not in issue.actual
    assert "???" in issue.expected
    assert [(item.kind, item.start_line, item.end_line) for item in issue.evidence if item.kind != "code"][:4] == [
        ("command", 9, 9), ("actual", 13, 13), ("expected", 17, 18), ("version", 22, 23)
    ]
    without_actual = ISSUE.split("### Pylint output")[0] + "### Expected behavior" + ISSUE.split("### Expected behavior")[1]
    no_actual_issue = analyze(without_actual)
    assert no_actual_issue.actual == "unknown" and plan_notes_probe(no_actual_issue) is None
    assert plan_notes_probe(analyze(ISSUE.replace("# YES: yes", "print('unexpected code')"))) is None
    assert plan_notes_probe(analyze(ISSUE.replace(' --notes=', ' && pylint --notes='))) is None


@pytest.mark.parametrize(
    ("candidate", "status", "missing", "reason"),
    [
        ({"status": "completed", "diagnostics": ((1, "YES"),)}, "failed", ["line 2 `???`: W0511"], None),
        ({"status": "completed", "diagnostics": ((1, "YES"), (2, "???"))}, "passed", [], None),
        ({"status": "execution_error", "reason": "cannot start"}, "not_run", None, "Candidate: cannot start"),
        ({"status": "crashed", "reason": "misc.py:12: NameError: label"}, "failed", None,
         "Candidate Pylint crashed at misc.py:12: NameError: label"),
    ],
)
def test_public_notes_comparison_uses_baseline_and_checks_each_line(candidate, status, missing, reason):
    probe = plan_notes_probe(analyze(ISSUE))
    assert probe is not None
    observed = diagnostics("/tmp/example/test.py:1:1: W0511: YES: yes (fixme)", probe.filename)
    report = compare_notes(probe, {"status": "completed", "diagnostics": observed}, candidate)
    assert report["baseline_reproduced"] is True and report["status"] == status
    assert report.get("missing_diagnostics") == missing and report.get("reason") == reason
    assert compare_notes(probe, {"status": "completed", "diagnostics": ()}, candidate)["status"] == "inconclusive"


def test_ranked_plan_uses_diagnostics_and_covers_different_functions():
    variants = [f"tests/checkers/unittest_misc.py::TestFixme::test_with_message[{i}]" for i in range(3)]
    distinct = [
        "tests/checkers/unittest_misc.py::TestFixme::test_empty_tag",
        "tests/checkers/unittest_import.py::TestImports::test_names",
    ]
    budget = {"candidates": variants + distinct, "max_tests": 3, "max_seconds": 45}
    plan = select(analyze(ISSUE), {}, {"paths": ["pylint/checkers/misc.py"]}, {}, budget)
    chosen = {row["id"] for row in plan["tests"]}
    assert set(distinct) <= chosen and len(chosen.intersection(variants)) == 1
    assert plan["ranked"][0]["components"]["changed_module"] is True
    assert plan["ranked"][0]["components"]["diagnostic_or_option"] is True
    assert [row["id"] for row in select({}, {}, "", {}, budget | {"ranked": False})["tests"]] == variants
