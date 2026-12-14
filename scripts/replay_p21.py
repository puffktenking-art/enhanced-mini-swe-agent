"""Recheck original-only observations from P2. No edits, Docker or model calls."""
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from a7lite.isolation import DEFAULT_DATA
from a7lite.verification import Checks
from a7lite.workspace import digest, load_task


def replay(folder, name):
    task, files = load_task(DEFAULT_DATA, name)
    rows = [json.loads(line) for line in (folder / name / "events.jsonl").read_text(encoding="utf8").splitlines()]
    original = {r["body"]: {k: r[k] for k in ("status", "returncode", "output") if k in r}
                for r in rows if r["event"] == "check" and r["sha"] == digest("") and r["kind"] == "probe"}
    roles = {}
    for r in rows:
        if r["event"] == "tool" and r["tool"] == "check":
            arg = json.loads(r["args"])
            if arg.get("kind") == "probe":
                roles.setdefault(arg["body"], arg["role"])

    def historical(task, patch, kind, body, seconds):
        assert not patch and kind == "probe"
        return original[body]

    def make(p21):
        # Admission reserves a pair even though this replay only inspects the base.
        return Checks(task, 2 * len(original), time.monotonic() + 90, lambda *a, **k: None, historical,
                      repo_files=files, lite_qualify=True, lite_diff=True, lite_evidence=True, behavior=True, p21=p21)

    old, new = make(False), make(True)
    counts = Counter()
    for body in original:
        a, b = [c.run("", "probe", body, roles[body]) for c in (old, new)]
        if a.get("qualified") is False:
            assert b["classification"] in ("REPRODUCED", "INVALID_TEST", "ENV_ERROR")
            counts["recovered" if b["classification"] == "REPRODUCED" else "still_excluded"] += 1
        else:
            assert b["classification"] in ("REPRODUCED", "BASE_CONTROL")
            counts["kept"] += 1
    print(name, "unique base probes", len(original), dict(counts))
    return counts


if __name__ == "__main__":
    run = ROOT / "runs/20261214-113417-387880-full"
    ids = json.loads((run / "settings.json").read_text(encoding="utf8"))["ids"]
    print("Total", dict(sum((replay(run, name) for name in ids), Counter())))
