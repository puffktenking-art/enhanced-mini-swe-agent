"""Lossless source-range sharing; retrieval order and all source lines are preserved."""

import hashlib
import json
import os
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path

from .retrieval import RepoContext


@lru_cache(maxsize=1)
def local_encoding():
    """Use the project's existing tokenizer cache, never a default C-drive cache."""
    cache_dir = Path(os.environ.get("TIKTOKEN_CACHE_DIR", "D:/projects/nlp/reports/function-audit/tiktoken"))
    entry = cache_dir / "fb374d419588a4632f3f557e76b4b70aebbca790"
    if not entry.is_file():
        return None
    if hashlib.sha256(entry.read_bytes()).hexdigest() != "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d":
        return None
    import tiktoken

    os.environ["TIKTOKEN_CACHE_DIR"] = str(cache_dir)
    return tiktoken.get_encoding("o200k_base")


def render_full_context(context: RepoContext, *, deduplicate: bool = False,
                        indent: int | None = 2) -> tuple[str, dict]:
    payload = asdict(context)
    original = json.dumps(payload, ensure_ascii=False, indent=indent)
    stats = {"requested": deduplicate, "applied": False, "original_chars": len(original),
             "rendered_chars": len(original), "source_lines": 0, "unique_source_lines": 0,
             "reason": "disabled"}
    if not deduplicate:
        return original, stats
    files = {}
    for hit in context.hits:
        lines = hit.snippet.split("\n")
        if len(lines) != hit.end_line - hit.start_line + 1:
            stats["reason"] = "source_range_mismatch"
            return original, stats
        source = files.setdefault(hit.path, {})
        for line, text in enumerate(lines, hit.start_line):
            if line in source and source[line] != text:
                stats["reason"] = "conflicting_source_lines"
                return original, stats
            source[line] = text
        stats["source_lines"] += len(lines)
    stats["unique_source_lines"] = sum(len(source) for source in files.values())
    if stats["source_lines"] == stats["unique_source_lines"]:
        stats["reason"] = "no_overlap"
        return original, stats
    blocks = []
    for path, source in files.items():
        groups = []
        for line in sorted(source):
            if not groups or line != groups[-1][-1] + 1:
                groups.append([])
            groups[-1].append(line)
        for group in groups:
            blocks.append({"id": f"code_{len(blocks) + 1}", "path": path,
                           "start_line": group[0], "end_line": group[-1],
                           "snippet": "\n".join(source[line] for line in group)})
    for hit in payload["hits"]:
        block = next(b for b in blocks if b["path"] == hit["path"] and
                     b["start_line"] <= hit["start_line"] <= hit["end_line"] <= b["end_line"])
        del hit["snippet"]
        hit["code_ref"] = block["id"]
    payload["source_blocks"] = blocks
    payload["source_format"] = (
        "shared_source_v1: hits keep their original ranking. Each code_ref points to a source_blocks id. "
        "A hit's exact code is that block's inclusive start_line..end_line slice using the hit's line numbers. "
        "Overlapping source is stored once; no code is summarized or omitted."
    )
    rendered = json.dumps(payload, ensure_ascii=False, indent=indent)
    if len(rendered) >= len(original):
        stats["reason"] = "not_shorter"
        return original, stats
    encoding = local_encoding()
    if encoding is None:
        stats["reason"] = "local_tokenizer_unavailable"
        return original, stats
    before_tokens, after_tokens = len(encoding.encode(original)), len(encoding.encode(rendered))
    stats.update(original_tokens=before_tokens, rendered_tokens=before_tokens, candidate_tokens=after_tokens)
    if after_tokens >= before_tokens:
        stats["reason"] = "not_fewer_tokens"
        return original, stats
    stats["rendered_tokens"] = after_tokens
    stats.update(applied=True, rendered_chars=len(rendered), reason="shared_source_ranges")
    return rendered, stats
