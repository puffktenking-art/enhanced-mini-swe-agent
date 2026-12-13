import pytest

from experiments.v8.focus import difference, edit_lines, render


def test_clean_intervals_apply_in_parallel():
    source = "def todo():\n    pass\n\nok = True\n"
    shown, allowed = render(source, [[1, 2], [4, 4]])
    assert "   2|    pass" in shown
    result = edit_lines(
        source,
        allowed,
        [
            {"start": 1, "end": 0, "code": "import os\n"},
            {"start": 2, "end": 2, "code": "    return os.name"},
            {"start": 4, "end": 4, "code": "done = True\n"},
        ],
    )
    assert result == "import os\ndef todo():\n    return os.name\n\ndone = True\n"
    assert b"+    return os.name" in difference("file.py", source, result)


@pytest.mark.parametrize(("lo", "hi"), [(0, 0), (3, 3), (1, 5), (3, 1), (1, 3), (4, 3)])
def test_unknown_intervals_are_rejected(lo, hi):
    with pytest.raises(ValueError):
        edit_lines("x=1\nx=2\nx=3\n", {1, 2}, [{"start": lo, "end": hi, "code": "pass"}])


def test_never_guess_range_overlap():
    with pytest.raises(ValueError):
        edit_lines(
            "a=2\nb=3\n", {1, 2}, [{"start": 1, "end": 2, "code": "a=1"}, {"start": 2, "end": 2, "code": "pass"}]
        )
