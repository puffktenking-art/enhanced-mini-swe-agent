"""Offline audit of whether a model re-proposed the already applied first patch."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from run import HERE, MODES, save, source, unified


def replayed(reply: dict, base: str, draft: str) -> bool:
    if isinstance(reply.get("diff"), str):
        return reply["diff"].replace("\r\n", "\n") == unified("subject.py", base, draft)
    edits = reply.get("edits")
    if not isinstance(edits, list) or not edits:
        return False
    text = base
    for edit in edits:
        if not isinstance(edit, dict) or edit.get("path") != "subject.py":
            return False
        old, new = edit.get("old"), edit.get("new")
        if not isinstance(old, str) or not old or not isinstance(new, str) or text.count(old) != 1:
            return False
        text = text.replace(old, new, 1)
    return text == draft


def main(run: Path):
    cases = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))
    manifest = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
    if hashlib.sha256((HERE / "cases.json").read_bytes()).hexdigest() != manifest["files"]["cases.json"]:
        raise ValueError("Development cases differ from the frozen run")
    rows = []
    for case in cases:
        for mode in MODES:
            dest = run / case["id"] / mode
            row = json.loads((dest / "result.json").read_text(encoding="utf-8"))
            trace = dest / row.get("attempt_directory", "") / "trace"
            usage = row["model_call"]
            raw = (trace / usage["response_ref"]).read_text(encoding="utf-8") if usage["response_ref"] else ""
            try:
                reply = json.loads(raw)
            except ValueError:
                reply = {}
            repeats = isinstance(reply, dict) and replayed(reply, source(case, "base"), source(case, "draft"))
            rows.append({"task": case["id"], "mode": mode, "replayed_p1": repeats, "unchanged_proposal": row["repeated_patch"],
                         "applied": row["applied"], "visible_pass": row["next_round_effective"], "resolved": row["resolved_dev"],
                         "root_top1": row["localization_hit_at_1"], "error": row["error"]})
    totals = {}
    for mode in MODES:
        group = [r for r in rows if r["mode"] == mode]
        totals[mode] = {"replayed_p1": sum(r["replayed_p1"] for r in group),
                        "repeated_or_unchanged": sum(r["replayed_p1"] or r["unchanged_proposal"] for r in group),
                        "rejected_replays": sum(r["replayed_p1"] and not r["applied"] for r in group),
                        "errors": dict(Counter(r["error"] for r in group if r["error"]))}
    save(run / "proposal-audit.json", {"summary": totals, "rows": rows})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    main(parser.parse_args().run)
