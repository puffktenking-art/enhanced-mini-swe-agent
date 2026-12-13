import pytest

from experiments.v8.rebase import exact_edits, rebase


def test_replay_anchors_use_unedited_files_and_preserve_actual_model_bytes():
    files = {"a.py": "a = 10\nb = 2\n", "b.py": "c = 3\n"}
    delta, result = exact_edits(
        files,
        [
            {"path": "a.py", "old": "10", "new": "2"},
            {"path": "b.py", "old": "3", "new": "13"},
            {"path": "a.py", "old": "2", "new": "21"},
        ],
    )
    assert result == {"a.py": "a = 2\nb = 21\n", "b.py": "c = 13\n"}
    assert files["a.py"] == "a = 10\nb = 2\n"
    assert delta.count(b"diff --git") == 2


@pytest.mark.parametrize(
    ("source", "anchors"),
    [("aaaa", ["aaa"]), ("a a", ["a"]), ("abcdef", ["abcd", "cdef"]), ("a b", ["a  b"])],
)
def test_refuse_overlapping_missing_and_nonunique_anchors(source, anchors):
    with pytest.raises(ValueError):
        exact_edits({"a.py": source}, [{"path": "a.py", "old": a, "new": "other"} for a in anchors])


def test_reject_non_source_paths_before_starting_any_container():
    for path in ("astroid/tests/some.py", "astroid/../other.py", "astroid/test_api.py", "outside.py"):
        with pytest.raises(ValueError, match="Unreviewed source path"):
            rebase("pylint-dev__astroid-1196", {"sources": {path: ""}}, b"", [{"path": path}])
