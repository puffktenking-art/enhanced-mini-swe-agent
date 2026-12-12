import pytest

from minisweagent.enhanced.repository.retrieval import RepositoryIndex
from minisweagent.enhanced.repository.shared_context import local_encoding
from minisweagent.enhanced.repository.v4.evidence import SourceMap
from minisweagent.enhanced.repository.v4.returns import BUDGET, return_note

CODE = """class Engine:
    def scale(self, data):
        raw = read(data)
        opts = init(data)
        response = transform(raw, opts) / factor(data)
        return response

    def fetch(self, value):
        data = read(value)
        return normalize(data)
"""
HEADER = "diff --git a/engine.py b/engine.py\n--- a/engine.py\n+++ b/engine.py\n"
BRANCH = "+        if raw:\n+            return raw\n"


@pytest.mark.parametrize(
    ("location", "inserted", "wanted"),
    [
        (4, BRANCH, "transform(raw, opts) / factor(data)"),
        (9, BRANCH, "return normalize(data)"),
        (6, BRANCH, ""),
        (4, "+        return raw\n", ""),
        (4, BRANCH.replace("return raw", "raw = None"), ""),
        (4, BRANCH.replace("+", "-"), ""),
    ],
)
def test_restrict_advice_to_insertions_before_existing_result_processing(tmp_path, location, inserted, wanted):
    enc = local_encoding()
    if not enc:
        pytest.skip("Requires o200k_base")
    (tmp_path / "engine.py").write_text(CODE)
    sources = SourceMap(RepositoryIndex.create(tmp_path, "base"))
    diff = HEADER + f"@@ -{location - 1},2 +{location - 1},4 @@\n context\n" + inserted
    note = return_note(sources, diff)
    assert (wanted in note and "engine.py:" in note) if wanted else not note
    assert len(enc.encode_ordinary(note)) <= BUDGET
    assert not return_note(sources, diff.replace("engine.py", "other.py"))
