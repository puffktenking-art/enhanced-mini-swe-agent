"""Targeted cases using a real temporary Python repository and the frozen index."""

from dataclasses import asdict
from pathlib import Path

import pytest

from minisweagent.enhanced.repository import retrieval, v3


@pytest.fixture
def index(tmp_path: Path) -> retrieval.RepositoryIndex:
    code = """def decode():
    return 1

def entry():
    return decode()

def wrapper():
    def nested():
        return decode()
    return 0

class Parser:
    def run(self):
        return self.normalize()

    def normalize(self):
        return 'normalize headers'
"""
    code += "    # long class body\n" * 170
    code += "    async def clean_header(self):\n        return 'clean header'\n"
    code += "class Other:\n    def convert_input(self):\n        return 'convert input'\n"
    code += "".join(f"def filler{i}():\n    return {i}\n" for i in range(8))
    (tmp_path / "library.py").write_text(code, encoding="utf-8")
    (tmp_path / "second.py").write_text("def unrelated_target():\n    return 0\n", encoding="utf-8")
    return retrieval.RepositoryIndex.create(tmp_path, "base")


def context(index: retrieval.RepositoryIndex, *names: str) -> retrieval.RepoContext:
    lookup = {s.symbol: s for s in index.snippets}
    hits = []
    for name in names:
        s = lookup[name]
        hits.append(retrieval.RetrievalHit(s.path, name, s.start_line, s.end_line, 1.0, "original", s.text))
    return retrieval.RepoContext("base", hits, len(index.edges), [], [], [])


@pytest.mark.parametrize(("caller", "callee"), [("entry", "decode"), ("Parser.run", "Parser.normalize")])
def test_expands_one_corroborated_direct_call(index: retrieval.RepositoryIndex, caller: str, callee: str) -> None:
    base = context(index, caller, *(f"filler{i}" for i in range(7)))
    before = asdict(base)
    result = v3.refine(index, callee, base, "V3-A")
    assert [h.symbol for h in result.hits[:2]] == [caller, callee]
    assert len(result.hits) == len(set(map(v3.key, result.hits))) == 8
    assert asdict(base) == before


def test_call_requires_both_signals(index: retrieval.RepositoryIndex) -> None:
    for name, query in [("wrapper", "decode"), ("entry", "unrelated_target")]:
        base = context(index, name)
        assert v3.refine(index, query, base, "V3-A") == base


def test_file_search_can_cross_class_but_class_search_cannot(index: retrieval.RepositoryIndex) -> None:
    base = context(index, "Parser")
    result = v3.refine(index, "convert_input", base, "V3-B")
    assert result.hits[0].symbol == "Other.convert_input"
    assert v3.refine(index, "convert_input", base, "V3-C") == base
    assert v3.refine(index, "unrelated_target", base, "V3-B") == base


def test_class_search_beyond_truncation_and_deduplication(index: retrieval.RepositoryIndex) -> None:
    for base in [context(index, "Parser"), context(index, "Parser", "Parser.clean_header")]:
        assert "clean_header" not in base.hits[0].snippet
        result = v3.refine(index, "clean_header", base, "V3-C")
        assert [h.symbol for h in result.hits] == ["Parser.clean_header", "Parser"]


def test_control_and_independence(index: retrieval.RepositoryIndex) -> None:
    query = "Parser.normalize headers"
    base = retrieval.retrieve_variant(index.root, "base", query, variant="issue_graph", top_k=8, index=index)
    before = asdict(base)
    for name in reversed(v3.VARIANTS):
        assert v3.refine(index, query, base, name) == v3.retrieve_v3(index, query, name)
    assert asdict(v3.retrieve_v3(index, query, "V1")) == before == asdict(base)
    with pytest.raises(ValueError):
        v3.refine(index, query, base, "unknown")
