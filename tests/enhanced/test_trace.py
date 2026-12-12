from pathlib import Path

import pytest

from minisweagent.enhanced.guidance import LINKED, TRACE, guidance
from minisweagent.enhanced.repository.retrieval import RepositoryIndex
from minisweagent.enhanced.repository.shared_context import local_encoding
from minisweagent.enhanced.repository.v4.evidence import SourceMap
from minisweagent.enhanced.repository.v4.trace import BUDGET, invocations, related_tests


def test_resolve_calls_and_visible_tests_without_guessing(tmp_path: Path):
    (tmp_path / "one.py").write_text(
        "class SpanVector:\n    def __init__(self): pass\ndef begin_export(): pass\ndef write_object(): pass\n",
        encoding="utf-8",
    )
    (tmp_path / "two.py").write_text("def write_object(): pass\n", encoding="utf-8")
    (tmp_path / "test_one.py").write_text(
        "def test_vector():\n    SpanVector()\n"
        "def test_boundary():\n    begin_export()\n"
        "def test_other():\n    SpanVectorShape()\n",
        encoding="utf-8",
    )
    idx = RepositoryIndex.create(tmp_path, "base")
    issue = "boundary regression\nlib.SpanVector(), begin_export(), write_object(), unknown_call(), open()"
    hits = invocations(issue, SourceMap(idx))
    assert [a.symbol for a in hits] == ["SpanVector.__init__", "begin_export"]
    assert [a.symbol for a in related_tests(idx, issue, hits)] == ["test_boundary", "test_vector"]
    assert not invocations("SpanVector and begin_export in prose", SourceMap(idx))
    assert not related_tests(idx, issue, [])


def test_supplements_do_not_reorder_or_copy_tests(tmp_path: Path):
    if not local_encoding():
        pytest.skip("Requires o200k_base")
    (tmp_path / "body.py").write_text("def parse_span(): return False\n", encoding="utf-8")
    (tmp_path / "test_body.py").write_text(
        "def test_span(): assert parse_span() == 'confidential body'\n", encoding="utf-8"
    )
    idx = RepositoryIndex.create(tmp_path, "base")
    issue = "parse_span() on empty input"
    trace = guidance(idx, issue, TRACE)
    assert trace.ranked == guidance(idx, issue, LINKED).ranked
    assert "test_span" in trace.text and "confidential body" not in trace.text
    assert trace.text.count("test_body.py:1") == 1
    assert 0 < trace.tokens <= BUDGET
    assert set(trace.links) <= trace.follow.seen
    assert not guidance(idx, "an unexpected failure", TRACE).text
