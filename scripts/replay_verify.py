"""Offline verification on saved Dev V0 trajectories and all 10 benchmark-dev targets. Zero API calls."""
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from a7lite.agent import Agent
from a7lite.evidence import diagnose_check, qualify_check
from a7lite.issue.parser import parse as parse_issue
from a7lite.issue.quality import coverage_gap, packages, recommend, validate_probe
from a7lite.navigation.context import Navigation
from a7lite.retrieval import Index
from a7lite.workspace import load_task

RUN_DIR = ROOT / "runs/20261213-170926-575222-full"
DATA_DIR = ROOT.parent / "benchmark-dev"


def replay_saved_trajectories():
    print("=== 1. Offline Replay of Saved V0 Dev Trajectories ===")
    assert RUN_DIR.is_dir(), f"Missing {RUN_DIR}"
    cfg = {"max_steps": 40, "max_checks": 8, "seconds": 600, "model": "deepseek-flash",
           "peak": [2, 0.04, 8], "off_peak": [1, 0.02, 4], "max_output": 1536}
    for task_dir in sorted(RUN_DIR.iterdir()):
        events_file = task_dir / "events.jsonl"
        if not events_file.is_file():
            continue
        name = task_dir.name
        task, files = load_task(DATA_DIR, name)
        events = [json.loads(line) for line in events_file.read_text(encoding="utf-8").splitlines() if line.strip()]

        # Build recorded check table keyed by (sha, kind, body)
        check_cache = {}
        edits = []
        checks_seq = []
        for ev in events:
            if ev["event"] == "check":
                check_cache[(ev["sha"], ev["kind"], ev["body"])] = {
                    "status": ev["status"], "output": ev.get("output", ""), "returncode": ev.get("returncode")
                }
            elif ev["event"] == "tool" and ev["tool"] == "edit":
                edits.append(json.loads(ev["args"]))
            elif ev["event"] == "tool" and ev["tool"] == "check":
                checks_seq.append(json.loads(ev["args"]))

        def replay_runner(_task, patch, kind, body, _timeout):
            from a7lite.workspace import digest
            hit = check_cache.get((digest(patch), kind, body))
            return hit if hit is not None else {"status": "unknown", "output": "Not in replay cache", "returncode": 1}

        class NoOpModel:
            calls = 0

        with tempfile.TemporaryDirectory(dir=ROOT / "tmp") as tmp_out:
            agent = Agent(task, files, cfg, "full", NoOpModel(), Path(tmp_out), lambda *a, **k: None,
                          runner=replay_runner, variant="full")
            for ed in edits:
                agent.dispatch("edit", ed)

            v0_runs = len([e for e in events if e["event"] == "check"])
            accepted = rejected = probe_errors = 0
            for chk in checks_seq:
                try:
                    res = agent.dispatch("check", chk)
                    if res.get("qualified") is False:
                        rejected += 1
                    else:
                        accepted += 1
                except ValueError:
                    probe_errors += 1

            gap = coverage_gap(agent.ws.diff(), agent.checks.passing_bodies(agent.ws.diff(), "issue"))
        nav_hits, _ = Navigation(files).initial(task["problem_statement"], trace=True)
        parsed = parse_issue(task["problem_statement"])
        recs = recommend(Navigation(files), task["problem_statement"], nav_hits)
        print(
            f"- {name}: V0_docker={v0_runs} -> V1_docker={agent.checks.runs} "
            f"(accepted={accepted}, rejected={rejected}, probe_rejected={probe_errors}), "
            f"status={agent.status()}, coverage_gap={bool(gap)}, "
            f"top1={nav_hits[0]['symbol'] if nav_hits else None}, rec_tests={recs}"
        )
        if name == "pydicom__pydicom-1694":
            assert rejected >= 2, "Expected pydicom setup crash and base-passing check to be rejected"
        if name == "marshmallow-code__marshmallow-1359":
            assert gap, "Expected marshmallow getattr fallback coverage gap to be flagged"
        if name == "pylint-dev__astroid-1196":
            assert rejected >= 3, "Expected astroid failing control probes on base to be rejected"


def eval_dev10_retrieval():
    print("\n=== 2. Offline Retrieval Comparison on 10 Dev Tasks ===")
    targets = json.loads((DATA_DIR / "function-targets.json").read_text(encoding="utf-8"))
    v0_top1 = v0_top3 = v1_top1 = v1_top3 = 0
    v0_chars = v1_chars = 0
    for name, info in sorted(targets.items()):
        task, files = load_task(DATA_DIR, name)
        want = {(t["path"], t["symbol"]) for t in info["targets"]}
        idx_v0 = Index(files)
        hits_v0 = idx_v0.find(task["problem_statement"], k=3)
        v0_chars += len(json.dumps(hits_v0))
        nav = Navigation(files, focus=True, links=True)
        hits_v1, nav_text = nav.initial(task["problem_statement"], trace=True)
        v1_chars += len(nav_text)

        def hit_at(hits, n):
            return any((h["path"], h["symbol"]) in want or
                       any(h["path"] == p and h["symbol"].startswith(s + ".") for p, s in want)
                       for h in hits[:n])

        v0_top1 += int(hit_at(hits_v0, 1))
        v0_top3 += int(hit_at(hits_v0, 3))
        v1_top1 += int(hit_at(hits_v1, 1))
        v1_top3 += int(hit_at(hits_v1, 3))
        print(
            f"- {name}: V0={[h['symbol'] for h in hits_v0[:2]]} "
            f"| V1={[h['symbol'] for h in hits_v1[:2]]} "
            f"| hit3(V0={hit_at(hits_v0,3)}, V1={hit_at(hits_v1,3)})"
        )
    print(f"Summary (n={len(targets)}): V0 Top1={v0_top1}/10 Top3={v0_top3}/10 ({v0_chars} chars) "
          f"vs V1 Top1={v1_top1}/10 Top3={v1_top3}/10 ({v1_chars} chars)")


if __name__ == "__main__":
    replay_saved_trajectories()
    eval_dev10_retrieval()
