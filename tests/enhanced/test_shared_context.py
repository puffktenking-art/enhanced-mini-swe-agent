import json
import random
from dataclasses import asdict

from minisweagent.enhanced.repository.retrieval import RepoContext, RetrievalHit
from minisweagent.enhanced.repository.shared_context import render_full_context


def reconstruct(payload, hit):
    if "snippet" in hit:
        return hit["snippet"]
    block = next(b for b in payload["source_blocks"] if b["id"] == hit["code_ref"])
    return "\n".join(block["snippet"].split("\n")[hit["start_line"] - block["start_line"]:
                                                       hit["end_line"] - block["start_line"] + 1])


def test_overlaps_preserve_every_hit_byte_rank_and_relation():
    lines = [f"    # 第{i}行: indentation, \\quotes\", and <tags> " + "detail " * 12 for i in range(180)]
    lines[9] = ""
    lines[10] = "\t# preserve tab"
    ranges = [(1, 160), (20, 130), (140, 180)]
    hits = [RetrievalHit("pkg/one.py", symbol, start, end, 4.0 - i, "BM25",
                         "\n".join(lines[start - 1:end]))
            for i, ((start, end), symbol) in enumerate(zip(ranges, ["Widget", "Widget.run", "Widget.finish"]))]
    context = RepoContext("base", hits, 1, ["some_other.py: parse failure"], [("pkg/one.py", "pkg/two.py")], [])
    rendered, stats = render_full_context(context, deduplicate=True)
    packed = json.loads(rendered)
    assert stats["applied"] and stats["rendered_chars"] < stats["original_chars"]
    assert stats["source_lines"] == 312 and stats["unique_source_lines"] == 180
    for original, candidate in zip(hits, packed["hits"]):
        assert reconstruct(packed, candidate) == original.snippet
        assert {k: v for k, v in candidate.items() if k != "code_ref"} == {
            k: v for k, v in asdict(original).items() if k != "snippet"}
    assert packed["relations"] == [["pkg/one.py", "pkg/two.py"]]
    assert packed["parse_errors"] == context.parse_errors
    assert asdict(context)["hits"][0]["snippet"] == hits[0].snippet


def test_random_nested_and_partial_ranges_roundtrip_without_extra_source():
    rng = random.Random(17)
    lines = [f"line {i}: " + "source " * 10 for i in range(300)]
    for _ in range(30):
        ranges = [(rng.randint(1, 140), rng.randint(160, 300)) for _ in range(8)]
        hits = [RetrievalHit("mod.py", f"symbol{i}", start, end, i, "BM25", "\n".join(lines[start - 1:end]))
                for i, (start, end) in enumerate(ranges)]
        context = RepoContext("base", hits, 1, [], [], [])
        text, stats = render_full_context(context, deduplicate=True)
        packed = json.loads(text)
        assert stats["applied"]
        assert [reconstruct(packed, h) for h in packed["hits"]] == [h.snippet for h in hits]
        before = {(h.path, n) for h in hits for n in range(h.start_line, h.end_line + 1)}
        after = [(b["path"], n) for b in packed["source_blocks"] for n in range(b["start_line"], b["end_line"] + 1)]
        assert set(after) == before and len(after) == len(set(after))


def test_no_cross_file_dedup_no_conflict_hiding_and_size_fallback():
    hit = RetrievalHit("a.py", "run", 1, 2, 1, "BM25", "def run():\n    return 1")
    contexts = [
        (RepoContext("b", [hit, RetrievalHit("other.py", "run", 1, 2, 1, "BM25", hit.snippet)], 2, [], [], []), "no_overlap"),
        (RepoContext("b", [hit, RetrievalHit("a.py", "run", 1, 2, 1, "BM25", "different\ntext")], 1, [], [], []), "conflicting_source_lines"),
        (RepoContext("b", [hit, hit], 1, [], [], []), "not_shorter"),
        (RepoContext("b", [RetrievalHit("a.py", "run", 1, 99, 1, "BM25", "short")], 1, [], [], []), "source_range_mismatch"),
    ]
    for context, reason in contexts:
        text, stats = render_full_context(context, deduplicate=True)
        assert not stats["applied"] and stats["reason"] == reason
        assert text == json.dumps(asdict(context), ensure_ascii=False, indent=2)


def test_disabled_is_exactly_the_original_serializer():
    context = RepoContext("b", [], 0, [], [], [])
    for indent in (None, 2):
        text, stats = render_full_context(context, indent=indent)
        assert text == json.dumps(asdict(context), ensure_ascii=False, indent=indent)
        assert not stats["requested"] and not stats["applied"]


def test_character_savings_do_not_override_a_token_increase():
    source = "\n".join(" " * 120 + "x" for _ in range(20))
    hit = RetrievalHit("a.py", "Widget", 1, 20, 1, "BM25", source)
    context = RepoContext("b", [hit, hit], 1, [], [], [])
    text, stats = render_full_context(context, deduplicate=True)
    assert stats["reason"] == "not_fewer_tokens" and not stats["applied"]
    assert stats["candidate_tokens"] >= stats["original_tokens"]
    assert text == json.dumps(asdict(context), ensure_ascii=False, indent=2)
