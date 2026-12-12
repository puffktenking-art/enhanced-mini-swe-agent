from dataclasses import asdict

import pytest

from minisweagent.enhanced.contracts import RepoContext, Snippet, TestResult
from minisweagent.enhanced.diagnosis.feedback import diagnose
from minisweagent.enhanced.diagnosis.root_cause import changed_regions
from minisweagent.enhanced.events import EventLog
from minisweagent.enhanced.patch.planner import retrieval_feedback

NODE = "tests/test_parser.py::test_none"
CTX = RepoContext("p1", [Snippet("pkg/parser.py", "parse", 3, 12, "def parse(value): ...")],
                  "graph@p1", neighbors={"parse": ["cli.run"]})


@pytest.mark.parametrize(("raw", "rc", "kind", "failed", "location", "assertion"), [
    (f"E   assert [] is None\ntests/test_parser.py:9: AssertionError\nFAILED {NODE} - assert [] is None",
     1, "AssertionError", NODE, ("tests/test_parser.py", 9), "assert [] is None"),
    ("pkg/parser.py:8: in parse\nE   TypeError: bad value\nFAILED t.py::test_parse[a b] - TypeError",
     1, "TypeError", "t.py::test_parse[a b]", ("pkg/parser.py", 8), None),
    ('Traceback (most recent call last):\n  File "pkg/parser.py", line 7, in parse\nImportError: cannot import name x',
     1, "ImportError", None, ("pkg/parser.py", 7), None),
    ("ERROR collecting tests/test_load.py\nE   ModuleNotFoundError: No module named 'plugin'",
     2, "ImportError", "tests/test_load.py", None, None),
    ('  File "pkg/parser.py", line 5\n    def parse(:\nSyntaxError: invalid syntax',
     2, "SyntaxError", None, ("pkg/parser.py", 5), None),
    ("pkg/parser.py:5: IndentationError: unexpected indent", 1, "SyntaxError", None, ("pkg/parser.py", 5), None),
    ("test run exceeded limit", 124, "Timeout", None, None, None),
    ("subprocess.TimeoutExpired: timed out after 2 seconds", -1, "Timeout", None, None, None),
    ("bash: pytest: command not found", 127, "EnvironmentError", None, None, None),
    ("Cannot connect to the Docker daemon", 1, "EnvironmentError", None, None, None),
    ("no tests ran in 0.01s", 5, "EnvironmentError", None, None, None),
    ("unrecognized native diagnostic 77", 1, "Unknown", None, None, None),
    ('FAIL: test_none (tests.test_parse.ParserTests.test_none)\n  File "tests/test_parse.py", line 18, in test_none\n'
     "    self.assertIsNone(value)\nAssertionError: [] is not None", 1, "AssertionError",
     "tests.test_parse.ParserTests.test_none", ("tests/test_parse.py", 18), "self.assertIsNone(value)"),
    ("ERROR: test_parse (pkg.ParserTests)\nTypeError: missing argument",
     1, "TypeError", "pkg.ParserTests.test_parse", None, None),
    ('  File "/testbed/pkg/fields.py", line 27, in bind\nAttributeError: missing attribute',
     1, "AttributeError", None, ("/testbed/pkg/fields.py", 27), None),
    ("E   pkg.errors.InvalidValueError: expected something else", 1, "InvalidValueError", None, None, None),
    ("ImportError: libexample.so.1: cannot open shared object file: No such file or directory",
     1, "EnvironmentError", None, None, None),
    ("except ValueError:\n1 passed in 0.02s", 0, "Passed", None, None, None),
    ("\x1b[31mFAILED t.py::test_shape[x-y]\x1b[0m - AssertionError\nE   assert 1 == 2",
     1, "AssertionError", "t.py::test_shape[x-y]", None, "assert 1 == 2"),
    ('  File "C:\\task\\pkg\\parser.py", line 8, in parse\nTypeError: expected list',
     1, "TypeError", None, ("C:/task/pkg/parser.py", 8), None),
    ("t.py::test_one FAILED [100%]\n>   assert value\nE   assert False",
     1, "AssertionError", "t.py::test_one", None, "assert False"),
    ("1 passed in 0.03s", 0, "Passed", None, None, None),
    ("OSError: No space left on device\nFAILED tests/t.py::test_write", 1,
     "EnvironmentError", "tests/t.py::test_write", None, None),
])
def test_labeled_logs(tmp_path, raw, rc, kind, failed, location, assertion):
    result = diagnose(TestResult("p1", stdout=raw, returncode=rc), CTX, "", [], events=EventLog(tmp_path))
    assert (result.category, result.regression_status) == (kind, "unknown")
    assert result.failed_tests == ([failed] if failed else [])
    if location:
        assert location in [(loc.path, loc.line) for loc in result.locations]
    if assertion:
        assert assertion in result.assertions
    assert (tmp_path / result.raw_log_ref).read_bytes() == raw.encode()


def test_baseline_evidence_ranking_and_raw_log_survive_clipping(tmp_path):
    raw = '  File "/testbed/pkg/parser.py", line 8, in parse\n' + 'E   assert [] is None\n' * 3000 + f"FAILED {NODE}"
    result = TestResult.from_execution("p1", {"output": raw, "returncode": 1}, statuses={NODE: "FAILED"},
                                       before_status={NODE: "PASSED"})
    diff = "--- a/pkg/parser.py\n+++ b/pkg/parser.py\n@@ -7,1 +7,1 @@\n-old\n+new\n"
    diag = diagnose(result, CTX, diff, [], events=EventLog(tmp_path))
    assert diag.category == "Regression" and diag.regressed_tests == [NODE]
    assert diag.error_type == "AssertionError" and "pkg/parser.py:8" in diag.hypothesis
    assert len(diag.evidence) < 10 and (tmp_path / diag.raw_log_ref).read_bytes() == raw.encode()
    assert retrieval_feedback(diag)["symbols"] == ["parse"] and diag.query_spec["neighbors"] == ["cli.run"]
    assert "raw_log" in retrieval_feedback(result) and "hypothesis" not in retrieval_feedback(result)
    old_failed = TestResult(**(asdict(result) | {"before_status": {NODE: "FAILED"}}))
    assert diagnose(old_failed, CTX, diff, [], events=EventLog(tmp_path)).regression_status == "pre_existing"
    stale = diagnose(result, RepoContext("old", CTX.snippets), diff, [], events=EventLog(tmp_path))
    assert stale.hypothesis == "unknown" and stale.query_spec["symbols"] == []
    env_failure = TestResult(**(asdict(result) | {"exception_info": "runner unavailable"}))
    assert diagnose(env_failure, CTX, diff, [], events=EventLog(tmp_path)).category == "EnvironmentError"


def test_hunk_context_is_not_reported_as_a_changed_neighbor(tmp_path):
    from minisweagent.enhanced.contracts import Diagnosis

    diff = "--- a/model.py\n+++ b/model.py\n@@ -1,5 +1,5 @@\n def value():\n-    return 0\n+    return 1\n \n def adjacent():\n     pass\n"
    assert changed_regions(diff) == [("model.py", 2, 2)]
    context = RepoContext("p1", [Snippet("model.py", "value", 1, 2, ""), Snippet("model.py", "adjacent", 4, 5, "")])
    log = TestResult("p1", stdout="FAILED t.py::test_x - AssertionError: expected 2, got 1", returncode=1)
    diag = diagnose(log, RepoContext.from_dict(asdict(context)), diff, [], events=EventLog(tmp_path))
    assert Diagnosis.from_dict(asdict(diag)) == diag
    assert diag.assertions == ["AssertionError: expected 2, got 1"]
    assert diag.query_spec["symbols"] == ["value"] and diag.hypothesis == "unknown"
    elsewhere = TestResult("p1", stdout='  File "/testbed/pkg/fields.py", line 27, in bind\nAttributeError: missing',
                           returncode=1)
    diag = diagnose(elsewhere, context, diff, [], events=EventLog(tmp_path))
    assert diag.hypothesis == "unknown" and "/testbed/pkg/fields.py:27" in diag.suggestion
    assert diag.query_spec["paths"] == ["/testbed/pkg/fields.py", "model.py"]
