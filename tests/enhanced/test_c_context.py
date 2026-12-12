import json
from dataclasses import asdict

from minisweagent.enhanced.repository.c_context import build_c_context, render_c_context
from minisweagent.enhanced.repository.retrieval import RepoContext, RetrievalHit, retrieve_variant


def resolve(payload, ref):
    if "inline_text" in ref:
        return ref["inline_text"]
    block = next(b for b in payload["source_blocks"] if b["id"] == ref["block_id"])
    assert block["path"] == ref["path"] and block["snapshot"] == ref["snapshot"]
    return "\n".join(block["text"].split("\n")[ref["start_line"] - block["start_line"]:
                                                   ref["end_line"] - block["start_line"] + 1])


def test_context_enrichment_retains_original_rank_source_and_decorators(tmp_path):
    package = tmp_path / "pkg"
    package.mkdir()
    source = ("from pkg.util import convert\nimport unrelated\nSETTING = 7\n"
              "class Widget:\n    @classmethod\n    def load(cls, raw):\n"
              "        value = convert(raw)\n        return value + SETTING\n"
              "    @property\n    def value(self):\n        return 0\n"
              "    @value.setter\n    def value(self, new):\n        self._value = new\n")
    (package / "main.py").write_text(source, encoding="utf-8")
    (package / "util.py").write_text("def convert(raw):\n    return int(raw)\n", encoding="utf-8")
    lines = source.splitlines()
    hits = [RetrievalHit("pkg/main.py", "Widget.load", 6, 7, 20, "BM25", "\n".join(lines[5:7])),
            RetrievalHit("pkg/main.py", "Widget.value", 13, 14, 10, "BM25", "\n".join(lines[12:14]))]
    context = RepoContext("base", hits, 2, [], [("pkg/main.py", "pkg/util.py"), ("pkg/main.py", "unrelated.py")],
                          [("pkg/main.py:load", "unknown:dynamic.call")])
    original = json.dumps(asdict(context))
    payload = build_c_context(context, tmp_path)
    assert json.dumps(asdict(context)) == original
    assert [h["symbol"] for h in payload["ranked_candidates"]] == [h.symbol for h in hits]
    for hit, candidate in zip(hits, payload["ranked_candidates"]):
        assert resolve(payload, candidate["retrieved_code"]) == hit.snippet
        assert candidate["definition"]["complete"]
        assert candidate["score"] == hit.score and candidate["reason"] == hit.reason
    load, setter = payload["ranked_candidates"]
    assert load["definition"]["decorators"] == ["classmethod"]
    assert "@classmethod" in resolve(payload, load["definition"]["shown_code"])
    assert "return value + SETTING" in resolve(payload, load["definition"]["shown_code"])
    assert setter["definition"]["decorators"] == ["value.setter"]
    assert resolve(payload, load["owner"]["header_code"]) == "class Widget:"
    assert any(c["target"] == "pkg.util.convert" for c in payload["direct_calls"])
    assert all(not c["target"].startswith("unknown:") for c in payload["direct_calls"])
    assert payload["relations"] == [("pkg/main.py", "pkg/util.py")]
    assert "unrelated" not in "\n".join(resolve(payload, i["code"]) for i in payload["imports"])
    assert any("SETTING = 7" in resolve(payload, d["code"]) for d in payload["dependencies"])
    rendered = render_c_context(payload)
    assert all(b["text"] in rendered for b in payload["source_blocks"])
    assert "complete=False" in rendered or "complete=True" in rendered


def test_large_classes_and_functions_have_explicit_missing_ranges(tmp_path):
    source = "class Huge:\n" + "\n".join(f"    x{i} = {i}" for i in range(200)) + "\n"
    source += "def long_function():\n" + "\n".join(f"    value{i} = {i}" for i in range(450)) + "\n"
    (tmp_path / "large.py").write_text(source, encoding="utf-8")
    lines = source.splitlines()
    hits = [RetrievalHit("large.py", "Huge", 1, 160, 2, "BM25", "\n".join(lines[:160])),
            RetrievalHit("large.py", "long_function", 202, 361, 1, "BM25", "\n".join(lines[201:361]))]
    payload = build_c_context(RepoContext("b", hits, 1, [], [], []), tmp_path)
    for hit, candidate in zip(hits, payload["ranked_candidates"]):
        assert resolve(payload, candidate["retrieved_code"]) == hit.snippet
        assert candidate["definition"]["not_shown"] and not candidate["definition"]["complete"]
    assert payload["ranked_candidates"][1]["definition"]["shown_code"]["end_line"] == 601


def test_syntax_failure_is_visible_without_changing_rank_or_needing_ast(tmp_path):
    (tmp_path / "good.py").write_text("def repair():\n    return 1\n", encoding="utf-8")
    bad = "def broken(:\n    return 2\n"
    (tmp_path / "bad.py").write_text(bad, encoding="utf-8")
    context = retrieve_variant(tmp_path, "b", "repair", variant="issue_graph")
    before = asdict(context)
    assert not any(h.path == "bad.py" for h in context.hits)
    payload = build_c_context(context, tmp_path, visible_failure='File "/testbed/bad.py", line 1\nSyntaxError')
    assert asdict(context) == before
    assert len(payload["ranked_candidates"]) == len(context.hits)
    window = next(w for w in payload["failure_windows"] if w["path"] == "bad.py")
    assert window["parse_status"] == "syntax_error" and window["reported_line"] == 1
    assert resolve(payload, window["code"]) == bad.rstrip("\n")
    external = build_c_context(context, tmp_path, visible_failure='File "/etc/private.py", line 2')
    assert external["failure_windows"] == []


def test_stale_excerpt_keeps_original_and_does_not_fake_a_current_definition(tmp_path):
    (tmp_path / "a.py").write_text("def now():\n    return 2\n", encoding="utf-8")
    hit = RetrievalHit("a.py", "old", 1, 2, 3, "BM25", "def old():\n    return 1")
    payload = build_c_context(RepoContext("b", [hit], 1, [], [], []), tmp_path)
    candidate = payload["ranked_candidates"][0]
    assert candidate["retrieved_code"]["snapshot"] == "retrieved_only"
    assert resolve(payload, candidate["retrieved_code"]) == hit.snippet
    assert candidate["definition"]["kind"] == "unmatched_excerpt"


def test_referenced_class_constant_is_included_without_the_whole_class(tmp_path):
    source = "class Widget:\n    LIMIT = 12\n    def convert(self, value):\n        return value + self.LIMIT\n"
    (tmp_path / "a.py").write_text(source, encoding="utf-8")
    hit = RetrievalHit("a.py", "Widget.convert", 3, 4, 1, "BM25", "\n".join(source.splitlines()[2:]))
    payload = build_c_context(RepoContext("b", [hit], 1, [], [], []), tmp_path)
    assert any("LIMIT = 12" in resolve(payload, d["code"]) for d in payload["dependencies"])
    assert len(payload["ranked_candidates"]) == 1
