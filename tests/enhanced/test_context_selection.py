from minisweagent.enhanced.repository.retrieval import RetrievalHit
from minisweagent.enhanced.retrieval_agent import select_context_hits


def test_context_preserves_ranking_without_forcing_graph_neighbor():
    hits = [RetrievalHit(f"file{i}.py", "function", 1, 2, 1.0,
                         "import graph" if i == 6 else "BM25", "pass") for i in range(8)]
    assert select_context_hits(hits) == hits[:3]
    assert hits[2].path == "file2.py"
    assert select_context_hits(hits[:5]) == hits[:3]
    assert select_context_hits([]) == []
