"""Intra-task L1 working-memory caches for Algo+L1.

All caches are strictly scoped to the current task workspace (zero cross-task leakage):
1. Selective file/line-range invalidation & explored-files summary.
2. Normalized search cache (reused across edits that do not touch hits) and inspect cache.
3. Fuzzy path hints for Unknown path errors, plus base-check negative cache and
   budget-lock guidance to eliminate late-step spinning.
"""
from __future__ import annotations

import difflib
from pathlib import PurePosixPath

from .algo import flexible_search, nearby_test_nodes, path_matches
from .workspace import digest, is_test


def _norm_query(query):
    return " ".join(str(query).strip().split())


def _norm_body(body):
    return " ".join(str(body).strip().split())


class L1Cache:
    """Task-scoped working memory for reads, searches, observations, paths, and failed checks."""

    def __init__(self, base_files, event):
        self.base_files = base_files
        self.event = event
        self.explored_reads = {}
        self.search_cache = {}
        self.search_history = {}
        self.inspect_cache = {}
        self.rejected_checks = {}
        self.hinted_symbols = set()
        self.budget_lock_hits = 0

    def invalidate_paths(self, paths, read_lines=None):
        """Drop line-view caches only for files modified or restored."""
        for path in paths:
            if read_lines is not None:
                read_lines.pop(path, None)
            self.explored_reads.pop(path, None)

    def record_read(self, path, start, count):
        """Track merged 1-based line intervals read on the active file revision."""
        lo = max(1, int(start))
        hi = lo + min(120, max(1, int(count))) - 1
        spans = self.explored_reads.setdefault(path, [])
        spans.append((lo, hi))
        spans.sort()
        merged = []
        for s, e in spans:
            if merged and s <= merged[-1][1] + 1:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
            else:
                merged.append((s, e))
        self.explored_reads[path] = merged

    def explored_summary(self, limit=6):
        """Compact summary of files and line ranges currently cached in L1."""
        return [
            f"{path}:{','.join(f'{s}-{e}' for s, e in spans[-3:])}"
            for path, spans in list(self.explored_reads.items())[-limit:]
        ]

    def lookup_search(self, ws, diff_sha, mode, scope, query):
        """Return a compact L1 hit object if an equivalent search result is unchanged."""
        norm = _norm_query(query)
        exact_key = (diff_sha, mode, scope, norm)
        if exact_key in self.search_cache:
            hits = self.search_cache[exact_key]
            self.event("l1_cache_hit", kind="search", reason="exact", scope=scope, mode=mode)
            return self._search_hit_payload(query, hits)

        # Safe cross-snapshot reuse for grep when edits cannot alter matching results.
        if mode == "grep":
            prev = self.search_history.get((mode, scope, norm))
            if prev is not None:
                prev_hits = prev["result"]
                changed = ws.history.get(ws.active, {})
                tests = scope == "tests"
                relevant_changed = {p: ws.files[p] for p in changed if is_test(p) == tests}
                if not relevant_changed:
                    self.search_cache[exact_key] = prev_hits
                    self.event("l1_cache_hit", kind="search", reason="unrelated_edits", scope=scope, mode=mode)
                    return self._search_hit_payload(query, prev_hits)
                if not (relevant_changed.keys() & prev["paths"]):
                    extra = flexible_search(relevant_changed, query, tests)
                    if not extra and not path_matches(relevant_changed, query, tests):
                        self.search_cache[exact_key] = prev_hits
                        self.event("l1_cache_hit", kind="search", reason="unchanged_delta", scope=scope, mode=mode)
                        return self._search_hit_payload(query, prev_hits)
        return None

    def store_search(self, diff_sha, mode, scope, query, result):
        norm = _norm_query(query)
        self.search_cache[(diff_sha, mode, scope, norm)] = result
        paths = {h["path"] for h in result if isinstance(h, dict) and "path" in h}
        self.search_history[(mode, scope, norm)] = {"result": result, "paths": paths}

    def _search_hit_payload(self, query, hits):
        paths = list(dict.fromkeys(h["path"] for h in hits if isinstance(h, dict) and "path" in h))
        return {
            "l1_cache_hit": True,
            "query": query,
            "cached_hits": len(hits),
            "paths": paths[:8],
            "explored_reads": self.explored_summary(),
            "note": "Identical search result already cached in L1. Reuse hits above or use a different query/read.",
        }

    def get_inspect(self, diff_sha, code):
        key = (diff_sha, code.strip())
        cached = self.inspect_cache.get(key)
        if cached is not None:
            self.event("l1_cache_hit", kind="inspect", sha=diff_sha)
            return {**cached, "cached": True}
        return None

    def store_inspect(self, diff_sha, code, result):
        self.inspect_cache[(diff_sha, code.strip())] = dict(result)

    def suggest_paths(self, query, files, *, editable_only=False, limit=3):
        """Find closest valid repository paths when read/edit fails with Unknown path."""
        clean = str(query).strip().replace("\\", "/").removeprefix("/testbed/").removeprefix("./")
        pool = [
            p for p in files
            if not editable_only or (p.endswith(".py") and not is_test(p))
        ]
        if not pool or not clean:
            return []
        q_low = clean.casefold()
        q_name = PurePosixPath(clean).name.casefold()
        q_stem = PurePosixPath(clean).stem.casefold()
        scored = []
        for path in pool:
            p_low = path.casefold()
            p_name = PurePosixPath(path).name.casefold()
            p_stem = PurePosixPath(path).stem.casefold()
            ratio = difflib.SequenceMatcher(None, q_low, p_low).ratio()
            exact_name = p_name == q_name
            suffix_hit = p_low.endswith(q_low) or q_low.endswith(p_low)
            stem_hit = bool(q_stem) and len(q_stem) >= 3 and q_stem in p_stem
            if exact_name or suffix_hit or stem_hit or ratio >= 0.45:
                scored.append((exact_name, suffix_hit, stem_hit, ratio, -len(path), path))
        scored.sort(reverse=True)
        suggestions = [row[-1] for row in scored[:limit]]
        if not suggestions:
            suggestions = difflib.get_close_matches(clean, pool, n=limit, cutoff=0.35)
        if suggestions:
            self.event("l1_path_hint", query=query, suggestions=suggestions, editable_only=editable_only)
        return suggestions

    def get_rejected_check(self, kind, role, body, *, control_suggestions=None):
        key = (kind, role, _norm_body(body))
        cached = self.rejected_checks.get(key)
        if cached is None:
            return None
        self.event("l1_cache_hit", kind="rejected_check", check_kind=kind, role=role)
        out = {
            **cached,
            "cached_rejection": True,
            "note": "Already invalid or failed on base (cached in L1). Do not retry the same check; change target or hypothesis.",
        }
        if role == "control" and control_suggestions:
            out["control_suggestions"] = control_suggestions[:2]
        return out

    def record_rejected_check(self, kind, role, body, result):
        key = (kind, role, _norm_body(body))
        self.rejected_checks[key] = dict(result)

    def budget_guidance(self, checks, patch_diff, err_msg):
        """Return actionable guidance when paired-check budget blocks new uncached checks."""
        remaining = max(0, checks.limit - checks.runs)
        self.budget_lock_hits += 1
        base_sha = digest("")
        cand_sha = digest(patch_diff)
        reusable = []
        if remaining >= 1:
            for (sha, kind, body), entry in checks.cache.items():
                if sha == base_sha and entry.get("status") in {"pass", "fail"}:
                    if (cand_sha, kind, body) not in checks.cache:
                        reusable.append(f"{kind} ({checks.specs.get((kind, body), 'cached')}): {body[:80]}")
                        if len(reusable) >= 2:
                            break
        self.event(
            "l1_budget_guidance",
            remaining=remaining,
            reusable=len(reusable),
            hits=self.budget_lock_hits,
            has_patch=bool(patch_diff),
        )
        if remaining >= 1 and reusable and self.budget_lock_hits == 1:
            return (
                f"{err_msg} Only checks already run on base cost 1 slot ({'; '.join(reusable)}). "
                "Either rerun one of those cached checks or run diff and submit."
            )
        if patch_diff:
            return (
                "Check budget is locked for new checks. Stop calling check; "
                "review your active patch with diff and call submit now."
            )
        return (
            "Check budget is locked for new checks. Make a focused edit using read/inspect evidence and submit."
        )

    def related_footer(self, index, path, start, count, title):
        """Attach one-line in-memory callers/callees/tests hint for newly read functions."""
        if not index or not path.endswith(".py") or is_test(path):
            return ""
        lo = max(1, int(start))
        hi = lo + min(120, max(1, int(count))) - 1
        owners = [
            row for row, *_ in index.entries
            if row["path"] == path and row["symbol"] != "<module>"
            and not (row["end"] < lo or row["start"] > hi)
        ]
        if not owners:
            return ""
        owner = min(owners, key=lambda r: r["end"] - r["start"])
        key = (path, owner["symbol"])
        if key in self.hinted_symbols:
            return ""
        parts = []
        try:
            rel = index.related(path, owner["symbol"])
        except (ValueError, KeyError):
            rel = {}
        links = []
        for label, group in (("callees", "possible_callees"), ("callers", "possible_callers")):
            items = [
                f"{x['path']}:{x['start']}"
                for x in (rel.get(group) or [])
                if x.get("path") and not (x["path"] == path and x["symbol"] == owner["symbol"])
            ][:2]
            if items:
                links.append(f"{label}={', '.join(items)}")
        parts.extend(links)
        tests = nearby_test_nodes(index, path, owner["start"], title, limit=2)
        if tests:
            parts.append(f"tests={', '.join(tests)}")
        self.hinted_symbols.add(key)
        if not parts:
            return ""
        return f"\n[L1 Related for {owner['symbol']}: {' | '.join(parts)}]"

    @staticmethod
    def choose_thinking(calls, has_patch, last_flags):
        """Compute-adaptive dual-mode routing: fast non-thinking for I/O, thinking for synthesis/debug."""
        if calls < 2:
            return False, "initial_explore"
        if last_flags.get("empty"):
            return False, "force_tool_call"
        if last_flags.get("failure"):
            return True, "debug_failure"
        if has_patch and last_flags.get("verified"):
            return False, "verified_closeout"
        if not has_patch:
            if last_flags.get("inspect") or (calls - 2) % 3 == 0:
                return True, "synthesize_patch"
            return False, "explore_io"
        if last_flags.get("edited"):
            return False, "verify_edit"
        if calls % 2 == 0:
            return True, "patch_refine"
        return False, "explore_io"
