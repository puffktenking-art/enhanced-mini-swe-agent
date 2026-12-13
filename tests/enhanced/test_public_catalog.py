import pytest

from minisweagent.enhanced.repository.retrieval import RepoContext, RepositoryIndex, RetrievalHit
from minisweagent.enhanced.repository.v4.catalog import catalog, public_node


@pytest.mark.parametrize(
    ("path", "name"),
    [
        ("tests/../test_api.py", "test_it"),
        ("-m/test_api.py", "test_it"),
        ("test_it.py;echo x", "test_it"),
        ("test_it.py", "test_it --pdb"),
        ("tests/test_it.py", "Case.test_it()"),
        ("tests/test_it.py", "Case.check_it"),
        ("src/impl.py", "test_parse"),
        ("/tmp/test_impl.py", "test_parse"),
        ("tests//test_impl.py", "test_parse"),
    ],
)
def test_reject_unusable_or_unsafe_nodes(path, name):
    assert not public_node(path, name)


def test_public_nodes_follow_imports_and_preserve_class_scope(tmp_path):
    (tmp_path / "api.py").write_text("def transform(data): return data * 2\n")
    (tmp_path / "other.py").write_text("def transform(data): return data\n")
    (tmp_path / "test_api.py").write_text(
        "from api import transform\n"
        "class TestPaths:\n"
        "    def test_nested(self): assert transform(2)==4\n"
        "def test_missing(): pass\n"
        "def test_unrelated(): pass\n"
    )
    index = RepositoryIndex.create(tmp_path, "rev")
    hits = [RetrievalHit(path, "transform", 1, 1, 1.0, "", "") for path in ["other.py", "api.py"]]
    ranked = RepoContext("rev", hits, 3, [], [], [])
    initial = catalog(index, "Missing nested behavior", ranked)
    (tmp_path / "test_new.py").write_text("def test_missing(): assert False\n")
    assert catalog(index, "Missing nested behavior", ranked) == initial
    nested = "test_api.py::TestPaths::test_nested"
    assert [c["id"] for c in initial.candidates] == [nested, "test_api.py::test_missing"]
    assert initial.graph["edges"] == [(nested, "api.py:transform")]
    index.refresh("other")
    with pytest.raises(ValueError, match="Stale"):
        catalog(index, "Missing", ranked)


def test_limit_and_ties_use_the_node_id(tmp_path):
    (tmp_path / "test_api.py").write_text("".join(f"def test_nested_{i:02}(): pass\n" for i in reversed(range(60))))
    index = RepositoryIndex.create(tmp_path, "r")
    ranked = RepoContext("r", [], 1, [], [], [])
    first = catalog(index, "Nested", ranked)
    assert len(first.candidates) == 48 and first.candidates[-1]["symbol"] == "test_nested_47"
    assert not catalog(index, "unrelated", ranked).candidates
