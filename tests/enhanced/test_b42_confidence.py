from dataclasses import replace
from pathlib import Path

import pytest

from minisweagent.enhanced.repository.retrieval import RepositoryIndex
from minisweagent.enhanced.repository.shared_context import local_encoding
from minisweagent.enhanced.repository.v3 import retrieve_v3
from minisweagent.enhanced.repository.v4.confidence import assess
from minisweagent.enhanced.repository.v4.evidence import Anchor, SourceMap
from minisweagent.enhanced.repository.v4.navigation import PREFIX
from minisweagent.enhanced.repository.v4.policy import deliver


@pytest.fixture
def repository(tmp_path: Path):
    for path, text in {
        "formats/encode.py": "class Encoder:\n    def bytes_value(self):\n        return 5\n",
        "formats/parse.py": "def parse_message():\n    return 1\n",
        "other/parse.py": "def parse_message():\n    return 2\n",
        "tests/test_parse.py": "def test_parse_message():\n    assert False\n",
    }.items():
        target = tmp_path / path
        target.parent.mkdir(exist_ok=True)
        target.write_text(text, encoding="utf-8")
    index = RepositoryIndex.create(tmp_path, "original")
    return SourceMap(index), retrieve_v3(index, "Encoder.bytes_value returns the wrong bytes", "V1")


def test_require_real_production_paths_and_unambiguous_names(repository):
    sources, _ = repository
    assert not sources.extract("tests/test_parse.py:1 parse.py:3 parse_message()")
    assert not sources.extract("/usr/lib/formats/encode.py:5 ../formats/encode.py:2 /testbed/../escape.py:1")
    assert sources.extract('File "/testbed/formats/encode.py", line 3') == {Anchor("formats/encode.py", 3)}
    assert sources.extract(r"formats\encode.py:2: in foo") == {Anchor("formats/encode.py", 2)}
    assert sources.extract("Encoder.bytes_value()") == {Anchor("formats/encode.py", 2, "Encoder.bytes_value")}


def test_low_evidence_does_not_inject_any_prefix(repository):
    sources, context = repository
    decision = deliver("error in test, expected output failed", context, sources)
    assert not decision.text and decision.tokens == decision.shown == 0
    assert decision.confidence.level == "low"
    with pytest.raises(ValueError, match="checkout"):
        assess("Encoder.bytes_value", replace(context, revision="changed"), sources)


@pytest.mark.parametrize(
    ("issue", "level", "preview"),
    [
        ("Encoder.bytes_value()", "high", True),
        ('File "/testbed/formats/encode.py", line 3', "high", True),
        ("See formats/encode.py", "medium", False),
        ("Encoder returns unexpected bytes", "medium", False),
    ],
)
def test_delivery_keeps_frozen_ranking_and_counts_prefix(repository, issue, level, preview):
    if local_encoding() is None:
        pytest.skip("Requires o200k_base")
    sources, context = repository
    frozen = tuple(context.hits)
    decision = deliver(issue, context, sources)
    assert decision.confidence.level == level
    assert decision.shown == len(frozen) and tuple(context.hits) == frozen
    assert ("return 5" in decision.text) is preview
    assert decision.tokens == len(local_encoding().encode_ordinary(PREFIX + decision.text))
    assert 0 < decision.tokens <= (500 if preview else 400)
