from dataclasses import asdict

import pytest

from minisweagent.enhanced.repair.failure_routing import failure_excerpt, repository_path, route_failure


@pytest.mark.parametrize(("output", "kind", "action"), [
    ('  File "/testbed/app/calc.py", line 8\nSyntaxError: invalid syntax', "source_syntax", "revise_patch"),
    ('  File "/testbed/test_repro.py", line 1\nSyntaxError: unexpected character', "test_syntax", "repair_test"),
    ('app/calc.py:8: in total\nE   AssertionError: 1 != 2', "known_location", "revise_patch"),
    ('  File "/testbed/app/worker.py", line 9, in run\nValueError: bad', "new_location", "search"),
    ('  File "/testbed/test_repro.py", line 8\nAssertionError: bad', "behavior_failure", "diagnose"),
    ("ERROR: file or directory not found: tests/test_missing.py", "test_setup", "repair_test"),
    ("Unable to load file x.py:\n[Errno 2] No such file or directory: 'x.py'", "test_setup", "repair_test"),
    ("ModuleNotFoundError: No module named 'dependency'", "import_unresolved", "diagnose"),
    ("Error response from daemon: No such container: example", "environment", "environment"),
    ("AssertionError: expected 'Cannot connect to the Docker daemon'", "behavior_failure", "diagnose"),
    ("Ran 0 tests in 0.00s", "test_setup", "repair_test"),
    ("Timeout after 45 seconds", "unknown", "diagnose"),
    ('File "/usr/lib/site-packages/lib.py", line 1\nValueError: bad', "unknown", "diagnose"),
    ('ImportError: cannot import name \'Thing\' from \'app.calc\' (/testbed/app/calc.py)', "known_location", "revise_patch"),
])
def test_evidence_routes_without_assuming_all_failures_are_location_errors(output, kind, action):
    route = route_failure("python test_repro.py", output, known_paths={"app/calc.py"})
    assert (route.kind, route.action) == (kind, action)
    assert route.request_retrieval == (action == "search")
    assert asdict(route)["reason"]


def test_windows_mapping_and_current_unparseable_source_window(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app/calc.py").write_text("def broken(:\n    return 1\n", encoding="utf-8")
    route = route_failure("python -m unittest", 'File "D:\\run\\app\\calc.py", line 1\nSyntaxError: bad',
                          known_paths=set(), execution_root="D:/run")
    assert route.kind == "source_syntax" and route.frames[0].path == "app/calc.py"
    assert "1: def broken(:" in failure_excerpt(route, tmp_path)
    assert repository_path("/testbed/../secret.py") is None
    assert repository_path("C:/secret.py", "D:/run") is None
