from pathlib import Path

import pytest

from minisweagent.enhanced.guidance import COMBINED, LINKED, guidance
from minisweagent.enhanced.repository.retrieval import RepoContext, RepositoryIndex, RetrievalHit
from minisweagent.enhanced.repository.shared_context import local_encoding
from minisweagent.enhanced.repository.v4.links import BUDGET, neighbours

CODE = """class Parent:
    def bind_property(self, arg):
        self.owner = arg

    @property
    def top_level(self):
        current = self
        while current.owner:
            current = current.owner
        return current

class Payload(Parent):
    def bind_property(self, arg):
        super().bind_property(arg)
        return arg

    def from_value(self, value):
        return value

    def load_value(self, value):
        return self.from_value(value)

class Other:
    def load_value(self, value):
        return self.from_value(value)
"""


def source(root: Path):
    (root / "engine.py").write_text(CODE, encoding="utf-8")
    return RepositoryIndex.create(root, "rev")


def test_links_are_grounded_in_the_correct_class(tmp_path):
    index = source(tmp_path)
    hits = [
        RetrievalHit(s.path, s.symbol, s.start_line, s.end_line, 1.0, "from issue", s.text)
        for s in index.snippets
        if s.symbol in {"Payload.bind_property", "Payload.from_value"}
    ]
    context = RepoContext("rev", hits, 1, [], [], [])
    result = neighbours(index, context, 2)
    assert {(e.reason, e.target.symbol) for e in result} == {
        ("super", "Parent.bind_property"),
        ("reads base state", "Parent.top_level"),
        ("used by", "Payload.load_value"),
    }
    assert not neighbours(index, context, 0)
    with pytest.raises(ValueError):
        neighbours(index, context, 3)


def test_links_keep_rank_and_bound_message_size(tmp_path):
    if not local_encoding():
        pytest.skip("Requires o200k_base")
    index = source(tmp_path)
    issue = "Payload.bind_property(arg) should keep the value"
    expected = guidance(index, issue, COMBINED)
    actual = guidance(index, issue, LINKED)
    assert expected.ranked == actual.ranked
    assert actual.confidence == "high"
    assert 0 < actual.tokens <= BUDGET
    assert actual.text == guidance(index, issue, LINKED).text
    assert set(actual.links) <= actual.follow.seen
    weak = guidance(index, "unexpected failure", LINKED)
    assert not weak.text and not weak.links and weak.shown == 0
