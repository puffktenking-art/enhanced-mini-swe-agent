import pytest

from experiments.v8.align import align


@pytest.mark.parametrize(
    ("text", "code", "last"),
    [
        ("data = [\n  1,\n]\n", "data = [0, 1,\n]", 2),
        ("def work():\n    pass\n", "def work():", 0),
    ],
)
def test_exact_boundary(text, code, last):
    source = text if last else "# comment\n" + text
    edits = [{"start": 1, "end": last or 1, "code": code}]
    new, adjusted = align(source, set(range(1, 4)), edits)
    assert adjusted[0]["code"] == code and adjusted[0]["end"] == edits[0]["end"] + 1
    compile(new, "x.py", "exec")


def test_reject_guess_or_already_valid():
    with pytest.raises(ValueError):
        align("a = 1\n", {1}, [{"start": 1, "end": 1, "code": "a = 2"}])
    with pytest.raises(ValueError):
        align("a = 1\n", {1}, [{"start": 1, "end": 1, "code": "a = ["}])
