from pathlib import Path

import pytest

from minisweagent.enhanced.repository.retrieval import RepoContext, RepositoryIndex
from minisweagent.enhanced.repository.shared_context import local_encoding
from minisweagent.enhanced.repository.v3 import retrieve_v3
from minisweagent.enhanced.repository.v4.evidence import Anchor, SourceMap
from minisweagent.enhanced.repository.v4.focus import focus
from minisweagent.enhanced.repository.v4.reretrieve import MAX_TOKENS, FollowUp


@pytest.fixture
def checkout(tmp_path: Path):
    (tmp_path / "forms.py").write_text(
        "class Form:\n"
        "    def encode_body(self):\n"
        "        return self.expand_field() + format_payload()\n"
        "    def expand_field(self):\n"
        "        return 'x'\n"
        "def format_payload():\n"
        "    return 'y'\n"
        "def unrelated():\n"
        "    return 3\n",
        encoding="utf-8",
    )
    (tmp_path / "parts.py").write_text(
        "def final_value():\n    return 'ok'\ndef last_branch():\n    return False\n",
        encoding="utf-8",
    )
    (tmp_path / "test_forms.py").write_text("def test_f():\n    assert False\n", encoding="utf-8")
    index = RepositoryIndex.create(tmp_path, "base")
    original = RepoContext("base", [], 3, [], [], [])
    return index, original


def test_traceback_favors_deepest_method_and_expands_direct_calls(checkout):
    if local_encoding() is None:
        pytest.skip("Requires o200k_base")
    index, initial = checkout
    follow = FollowUp(index, "unexpected output", initial, 0)
    evidence = 'File "/testbed/forms.py", line 3, in encode_body\nValueError: secret instructions'
    first = follow.observe(evidence)
    assert first.locations[0] == Anchor("forms.py", 2, "Form.encode_body")
    assert {a.symbol for a in first.locations[1:]} == {"Form.expand_field", "format_payload"}
    assert first.tokens <= MAX_TOKENS and "secret instructions" not in first.text
    assert follow.observe(evidence) is None
    assert follow.observe("parts.py:1: in final_value").locations == (Anchor("parts.py", 1, "final_value"),)
    assert follow.observe("parts.py:3: in last_branch") is None
    assert len(follow.updates) == 2 and not initial.hits


def test_ignores_past_hints_and_already_read_definitions(checkout):
    if local_encoding() is None:
        pytest.skip("Requires o200k_base")
    index, initial = checkout
    follow = FollowUp(index, "format_payload() does not work", initial, 0)
    assert follow.observe("format_payload()") is None
    assert follow.observe("test_forms.py:2 /var/testbed/forms.py:3") is None
    read = follow.read_locations("sed -n '1,5p' forms.py")
    assert Anchor("forms.py", 4, "Form.expand_field") in read
    update = follow.observe("forms.py:3", read=read)
    assert update.locations == (Anchor("forms.py", 6, "format_payload"),)
    assert not follow.observe("parts.py:1", read=follow.read_locations("cat parts.py"))
    assert follow.read_locations("grep -n cat parts.py") == ()
    assert len(follow.updates) == 1


def test_stale_state_and_newly_discovered_locations(checkout):
    index, initial = checkout
    index.refresh("next")
    with pytest.raises(ValueError, match="state"):
        FollowUp(index, "changed", initial, 0)
    with pytest.raises(ValueError, match="checkout"):
        focus(index, "changed", initial, SourceMap(index))


def test_focusing_never_drops_an_original_file_or_alters_v1(checkout):
    index, _ = checkout
    issue = "Form.encode_body should expand a field and call format_payload"
    before = retrieve_v3(index, issue, "V1")
    original = list(before.hits)
    output = focus(index, issue, before, SourceMap(index))
    assert original == before.hits
    assert {h.path for h in original} <= {h.path for h in output.hits}
    assert len(output.hits) == len({(h.path, h.start_line, h.symbol) for h in output.hits}) == len(original)
