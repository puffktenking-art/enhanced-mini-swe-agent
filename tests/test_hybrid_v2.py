import pytest

from a7lite.agent import Agent
from a7lite.features import resolve
from a7lite.navigation.context import Navigation, address
from a7lite.navigation.hybrid import key, locate
from a7lite.navigation.hybrid_v2 import initial, rerank, _neighbors, HINT_CHARS


def test_v2_is_optional():
    assert resolve("hybrid-v2","full") == resolve("b","full") | {"hybrid-v2"}
    assert resolve("hybrid-v2","full",disable="b42") == frozenset()
    assert resolve("hybrid-v2","full",disable="hybrid-v2") == resolve("b","full")
    assert resolve("bc","full",enable="hybrid-v2") == resolve("bc","full") | {"hybrid-v2"}
    assert "hybrid-v2" not in resolve("full","full")
    with pytest.raises(ValueError):
        resolve("hybrid", "full", enable="hybrid-v2")


def test_retrieval_text_matches_agent_before_first_api_call(tmp_path):
    files = {f"m{i}.py": f"def value_{i}(data):\n    return data + 123456789\n" for i in range(10)}
    files["tests/test_m.py"] = "def value(data):\n    return data\n"
    q = "value data failure"
    idx = Navigation(files)
    old = locate(idx,q)
    hits, more, text = initial(idx,q)
    assert locate(idx,q) == old
    events = {}
    def record(kind, **kw):
        events[kind] = kw
    a = Agent(dict(repo="pkg",problem_statement=q), files, dict(seconds=60,max_checks=8),
              "full", None, tmp_path, record, variant="hybrid-v2")
    assert a.tool_calls == 0 and a.messages[-1]["content"].endswith(text)
    assert events["retrieval"]["local_candidates"] == hits
    assert events["retrieval"]["supplemental"] == more
    assert len(hits)==8 and len(more)==2 and len(text)<=HINT_CHARS
    shown = hits[:3] + more
    assert len({key(h) for h in shown}) == len(shown)
    assert all(address(h) in text for h in shown)
    assert "123456789" not in text and "tests/" not in text
    assert a.followup.seen == {(h["path"], h["symbol"]) for h in shown}


def test_unique_calls_can_surface_beyond_top_three():
    files = {"a.py": "\n".join(f"def sample{i}(): return 0" for i in range(6))}
    idx = Navigation(files)
    seeds = [idx.names[f"sample{i}"][0] | {"score": 9.0, "why":"frame"} for i in range(3)]
    hits, more, text = rerank(idx, "sample5()", seeds, seeds)
    assert more[0]["symbol"] == "sample5" and more[0]["why"] == "issue call"
    assert text.count("sample5") == 1
    assert hits[:3] == sorted(hits[:3], key=key)


def test_only_unambiguous_in_file_edges():
    idx = Navigation({"a.py": "def entry(): return next_fn(), tail()\ndef next_fn(): return nested()\n"
                       "def nested(): pass\nclass A:\n    def tail(self): pass\nclass B:\n    def tail(self): pass\n",
                      "b.py": "def next_fn(): pass"})
    assert _neighbors(idx, {("a.py","entry",1)}, ["a.py"]) == {("a.py","next_fn",2)}


def test_new_local_candidates_and_no_class_duplication():
    idx = Navigation({"a.py":"class Box:\n    def __init__(self): pass\n    def process(self): return self.unpack()\n"
                      "    def unpack(self): return 'invalid encoding'\n"})
    seed = [idx.names["process"][0] | {"score":1.0, "why":"lex"}]
    hits, _, _ = rerank(idx, "invalid encoding", seed, seed)
    assert "Box.unpack" in [h["symbol"] for h in hits[:3]]
    hits, _, _ = initial(idx, "Box().process() fails with invalid encoding")
    assert "Box" not in [h["symbol"] for h in hits[:3]]
