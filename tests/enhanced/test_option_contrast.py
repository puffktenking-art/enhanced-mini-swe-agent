"""A contrast must be grounded in a literal production comparison."""

import pytest

from minisweagent.enhanced.repository.retrieval import RepositoryIndex
from minisweagent.enhanced.repository.v4.contrast import contrast_note, iterator_note
from minisweagent.enhanced.repository.v4.evidence import SourceMap

CLAIM = """Mode 'alpha' fails, but 'beta' and 'gamma' work."""


def test_find_a_single_missing_mode_in_a_multiline_check(tmp_path):
    (tmp_path / "driver.py").write_text(
        "class Encoder:\n    def transform(self, option):\n"
        "        return option not in (\n            'beta', 'other', 'gamma',\n        )\n"
    )
    sources = SourceMap(RepositoryIndex.create(tmp_path, "base"))
    note = contrast_note(sources, [CLAIM])
    assert "driver.py:3" in note and "beta, gamma" in note and "omitting alpha" in note
    assert "Mode" not in note and not contrast_note(sources, ["'alpha' differs from 'beta'"])


@pytest.mark.parametrize(
    ("name", "expr"),
    [
        ("test_driver.py", "x in ('beta', 'gamma')"),
        ("driver.py", "x in ('alpha', 'beta', 'gamma')"),
        ("driver.py", "x in ('beta', 'gamma', default)"),
        ("driver.py", "x in ('alpha', 'extra')"),
        ("driver.py", "('beta', 'gamma')"),
        ("driver.py", '''"x in ('beta', 'gamma')"'''),
    ],
)
def test_ignore_ambiguous_or_unrelated_occurrences(tmp_path, name, expr):
    (tmp_path / name).write_text(f"def lookup(x):\n    return {expr}\n")
    sources = SourceMap(RepositoryIndex.create(tmp_path, "base"))
    assert not contrast_note(sources, [CLAIM])


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ("+for part in node.expand():", True),
        ("+head = next(node.expand())", True),
        ("+head = node.expand()", False),
        ("+head = next(node.lookup())", False),
        ("+head = next(node.expand())\n+except ParseError:", False),
        ("-for part in node.expand():", False),
    ],
)
def test_iterator_failure_requires_a_corresponding_caller(tmp_path, change, match):
    (tmp_path / "source.py").write_text(
        "def first(node):\n    try:\n        return next(node.expand())\n"
        "    except (ParseError, StopIteration):\n        return None\n"
    )
    sources = SourceMap(RepositoryIndex.create(tmp_path, "base"))
    note = iterator_note(sources, "+++ b/source.py\n@@\n" + change)
    assert bool(note) == match
    if match:
        assert "source.py:2" in note and "ParseError" in note and ".expand()" in note
    assert not iterator_note(sources, "+++ b/other.py\n" + change)
