"""Standalone B4.2 smoke test, including the V1-Light prompt budget."""

from pathlib import Path

import pytest

from minisweagent.enhanced.repository.retrieval import RepositoryIndex
from minisweagent.enhanced.repository.shared_context import local_encoding
from minisweagent.enhanced.repository.v3 import retrieve_v3
from minisweagent.enhanced.repository.v4.navigation import PREFIX, TARGET_TOKENS, render_navigation


def test_light_navigation_without_patch_agent(tmp_path: Path) -> None:
    encoding = local_encoding()
    if encoding is None:
        pytest.skip("Prepare the o200k_base cache as described in docs/team/b-server-zh.md")
    source = "".join(f"def normalize_{n}():\n    return {n}\n" for n in range(10))
    (tmp_path / "formats.py").write_text(source, encoding="utf-8")
    index = RepositoryIndex.create(tmp_path, "base")
    ranked = retrieve_v3(index, "normalize", "V1")
    assert len(ranked.hits) == 8
    prompt = render_navigation(ranked)
    for rank, hit in enumerate(ranked.hits, 1):
        assert prompt.splitlines()[rank] == f"#{rank} {hit.path}:{hit.start_line}-{hit.end_line} {hit.symbol}"
        assert (f"#{rank} L" in prompt) == (rank <= 3)
    assert len(encoding.encode_ordinary(PREFIX + prompt)) <= TARGET_TOKENS
