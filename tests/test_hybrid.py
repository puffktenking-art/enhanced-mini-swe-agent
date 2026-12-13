from a7lite.agent import Agent
from a7lite.features import resolve
from a7lite.navigation.context import Navigation, address
from a7lite.navigation.hybrid import locate, render


def test_hybrid_is_opt_in_and_only_shows_three_locations(tmp_path):
    assert resolve("hybrid", "full") == resolve("b", "full") | {"hybrid"}
    assert resolve("hybrid", "full", disable="hybrid") == resolve("b", "full")
    assert resolve("hybrid", "full", disable="b42") == frozenset()
    assert "hybrid" not in resolve("full", "full")
    files = {f"m{i}.py": f"def convert_{i}(value):\n    return value + 123456789\n" for i in range(10)}
    task = {"problem_statement": "convert a value", "repo": "example"}
    events = {}
    def record(name, **kwargs):
        events[name] = kwargs
    agent = Agent(task, files, dict(seconds=60, max_checks=8), "full", object(), tmp_path, record,
                  variant="hybrid")
    hits = events["retrieval"]["local_candidates"]
    assert len(hits) == 8 and events["retrieval"]["hits"] == hits[:3]
    prompt = agent.messages[-1]["content"]
    assert prompt.endswith(render(hits)) and "123456789" not in prompt
    assert all((address(h) in prompt) == (i < 3) for i, h in enumerate(hits))
    assert agent.tool_calls == 0


def test_option_evidence_needs_a_real_membership_check_and_contrast():
    idx = Navigation({
        "a.py": "def handle(fmt):\n    return fmt in ('txt', 'csv', 'json')\n",
        "b.py": "def encode(fmt):\n    return fmt not in ['txt', 'csv']\n",
        "doc.py": "def demo():\n    return ['txt', 'csv']\n",
        "tests/test_hidden.py": "def encode(fmt):\n    return fmt in ['txt', 'csv']\n",
    })
    hits = locate(idx, "Fails for 'json', works for 'txt', 'csv'")
    assert [h["path"] for h in hits if h["why"] == "options"] == ["b.py"]
    assert all(not h["path"].startswith("tests/") for h in hits)
    assert all(h["why"] != "options" for h in locate(idx, "Try 'txt', 'csv', 'json'"))


def test_disambiguate_frame_and_method():
    source = "class Box:\n    def open(self):\n        return 1\n"
    idx = Navigation({"pkg/a.py": source, "another/a.py": source})
    hits = locate(idx, 'File "/site/pkg/a.py", line 3, in open')
    assert hits[0]["path"] == "pkg/a.py" and hits[0]["symbol"] == "Box.open"
    assert hits[0]["why"] == "frame"
    assert all(h["why"] != "frame" for h in locate(idx, 'File "a.py", line 3, in open'))


def test_version_fallback_requires_unique_class_and_no_exact_match():
    files = {"x.py": "class Reader:\n    pass\n"}
    assert locate(Navigation(files), "Reader3 failed")[0]["why"] == "name~"
    for other in ("Reader", "Reader3"):
        idx = Navigation(files | {"y.py": f"class {other}:\n    pass\n"})
        assert all(h["why"] != "name~" for h in locate(idx, "Reader3 failed"))


def test_constructor_needs_call_and_title_or_name():
    idx = Navigation({"wire.py": "class PacketReader:\n    def __init__(self, data):\n        self.data = data\n"})
    hits = locate(idx, "Packet reader fails on empty input\nlib.PacketReader([])")
    assert hits[0]["symbol"] == "PacketReader.__init__" and hits[0]["why"] == "constructor"
    assert all(h["why"] != "constructor" for h in locate(idx, "Packet reader has no data"))
