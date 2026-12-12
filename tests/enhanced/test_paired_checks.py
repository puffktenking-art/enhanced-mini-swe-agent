import pytest

from minisweagent.enhanced.repair.paired import Pair, assess_snapshot, choose_restore, split_test
from minisweagent.enhanced.repair.review import Status

CONTROL = Pair("test", "PASSED", "PASSED", False)
FIX = Pair("probe", "FAILED", "PASSED", True)
REGRESSION = Pair("test", "PASSED", "FAILED", False)


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (
            "cd /testbed && git diff -- module/path.py > patch.txt && sed -n '1,120p' patch.txt && python -m pytest -q tests/test_file.py -k 'named or other'",
            (
                "git diff -- module/path.py > patch.txt && sed -n '1,120p' patch.txt",
                "python -m pytest -q tests/test_file.py -k 'named or other'",
            ),
        ),
        (
            "git diff HEAD >patch.txt && pytest tests.py::test_assert",
            ("git diff HEAD >patch.txt", "pytest tests.py::test_assert"),
        ),
        ("git diff && pytest tests.py || true", None),
        ("git diff && pytest tests.py | tail", None),
        ("echo 'git diff && pytest tests.py'", None),
        ("cd /testbed && cd elsewhere && pytest test.py", None),
        ("echo 'x' > x.py && pytest test.py", None),
        ("git diff && pytest -k 'no explicit path'", None),
        ("git diff && pytest test.py\nwhoami", None),
        ("git diff $(echo path) && pytest tests/test_one.py", None),
        ("git diff && pytest test.py && echo done", None),
        (
            "cd /testbed && sed -n '1,80p' patch.txt && printf '\\n---\\n' && python - <<'DOC'\nassert check('a && b')\nDOC\n",
            ("sed -n '1,80p' patch.txt && printf '\\n---\\n'", "python - <<'DOC'\nassert check('a && b')\nDOC"),
        ),
        ("git diff && python <<PY\nassert check()\nPY", None),
        ("git diff && python <<'PY'\nassert check()\nPY\necho later\nPY", None),
        ("cat patch.txt && python <<'PY'\nassert check()\nPY\ntrue", None),
        ("git diff && python <<'Q'\nprint(source)\nQ", None),
        ("git diff && printf '$SECRET' && python <<'Q'\nassert check()\nQ", None),
        ("cat patch.txt && python <<'END'\nassert check()\nEND ", None),
    ],
)
def test_split_only_independent_actions(command, expected):
    assert split_test(command) == expected


def test_requires_matching_inputs_and_clear_behavior():
    assert assess_snapshot("patch", [FIX, CONTROL]).verified
    assert not assess_snapshot("patch", [FIX]).verified
    assert not assess_snapshot("", [FIX, CONTROL]).verified
    assert not assess_snapshot("patch", [Pair("shape", "FAILED", "PASSED", False), CONTROL]).verified
    assert not assess_snapshot("patch", [FIX, CONTROL, Pair("other", "FAILED", None, True)]).verified
    assert not assess_snapshot("patch", [FIX, CONTROL, Pair("other", "FAILED", "FAILED", True)]).verified
    assert assess_snapshot("patch", [FIX, REGRESSION]).status == Status.FAIL
    with pytest.raises(ValueError):
        assess_snapshot("patch", [FIX, CONTROL, CONTROL])


def test_restore_suggestions_require_a_known_regression_and_same_passing_controls():
    history = {1: [FIX, CONTROL], 2: [FIX, REGRESSION]}
    patches = {1: "first", 2: "second"}
    assert choose_restore(2, history, patches) == 1
    assert choose_restore(1, history, patches) is None
    assert choose_restore(2, history | {1: [FIX]}, patches) is None
    assert choose_restore(2, history | {1: [Pair("other", "FAILED", "PASSED", True), CONTROL]}, patches) is None
    assert choose_restore(2, history | {2: [FIX, Pair("test", "PASSED", None, False)]}, patches) is None
