from pathlib import Path

from minisweagent.enhanced.repository.retrieval import Snippet, retrieve_variant, traceback_symbol_scores


def test_traceback_symbols_survive_line_drift_and_keep_package_identity():
    snippets = [
        Snippet("src/pkg/fields.py", "DateField.bind", 50, 55, "def bind(self): pass"),
        Snippet("other/fields.py", "DateField.bind", 50, 55, "def bind(self): pass"),
        Snippet("src/pkg/fields.py", "DateField", 10, 60, "class DateField: ..."),
        Snippet("src/pkg/fields.py", "ListField.bind", 70, 75, "def bind(self): pass"),
    ]
    scores = traceback_symbol_scores(
        snippets, 'DateField fails inside ListField\nFile "/env/site-packages/pkg/fields.py", line 999, in bind'
    )
    assert scores[0] == scores[3] > 0
    assert scores[1] == scores[2] == 0
    assert traceback_symbol_scores(snippets, 'Failure\nFile "fields.py", line 999, in bind') == [0] * 4
    assert traceback_symbol_scores(snippets, "") == [0] * 4


def test_graph_support_does_not_reserve_slots_or_add_zero_evidence(tmp_path: Path):
    (tmp_path / "main.py").write_text(
        "import unrelated\n" + "\n".join(f"def repair_{i}():\n    return 'broken repair'" for i in range(10)),
        encoding="utf-8",
    )
    (tmp_path / "unrelated.py").write_text("def extra():\n    return None\n", encoding="utf-8")
    issue = "broken repair"
    old = retrieve_variant(tmp_path, "base", issue, variant="issue_graph")
    new = retrieve_variant(tmp_path, "base", issue, variant="issue_graph_v2")
    assert any(hit.path == "unrelated.py" for hit in old.hits)
    assert len(new.hits) == 8 and all(hit.path == "main.py" for hit in new.hits)
    assert len({(h.path, h.symbol, h.start_line) for h in new.hits}) == 8


def test_v2_ranks_visible_traceback_function_and_preserves_context_contract(tmp_path: Path):
    package = tmp_path / "src" / "widget"
    package.mkdir(parents=True)
    (package / "fields.py").write_text(
        "class DateField:\n    def bind(self):\n        return 0\n"
        "class ListField:\n    def bind(self):\n        return 1\n", encoding="utf-8"
    )
    result = retrieve_variant(
        tmp_path, "base", 'DateField fails\nFile "/env/widget/fields.py", line 900, in bind',
        variant="issue_graph_v2", top_k=3,
    )
    assert result.hits[0].symbol == "DateField.bind"
    assert "traceback symbol" in result.hits[0].reason
    assert result.revision == "base" and result.files_indexed == 1 and not result.parse_errors
    assert result.hits[0].start_line == 2 and "return 0" in result.hits[0].snippet
