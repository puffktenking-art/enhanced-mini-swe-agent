"""Offline replay verification of 4.6 Lite against the saved Hybrid V2 Dev3 trajectories (zero API calls)."""
import hashlib
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from a7lite.agent import Agent
from a7lite.verification_lite import INVALID_TEST, REGRESSION, UNVERIFIED, VERIFIED
from a7lite.workspace import digest, load_task

RUN_DIR = ROOT / "runs/20261213-224912-485280-full"
DATA_DIR = ROOT.parent / "benchmark-dev"
HYBRID_V2_PATH = ROOT / "src/a7lite/navigation/hybrid_v2.py"


def replay_task(task_dir):
    name = task_dir.name
    task, files = load_task(DATA_DIR, name)
    events = [
        json.loads(line)
        for line in (task_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    check_cache = {
        (ev["sha"], ev["kind"], ev["body"]): {
            "status": ev["status"],
            "output": ev.get("output", ""),
            "returncode": ev.get("returncode"),
        }
        for ev in events
        if ev["event"] == "check"
    }
    cfg = json.loads((RUN_DIR / "settings.json").read_text(encoding="utf-8"))["config"]
    cfg = dict(cfg, max_steps=40)

    def replay_runner(_task, patch, kind, body, _sec):
        hit = check_cache.get((digest(patch), kind, body))
        if hit is not None:
            return hit
        # Synthesize realistic result only if a pre-flight missed item had been blocked in baseline.
        return {"status": "unknown", "output": "Not in replay cache", "returncode": 1}

    class NoOpModel:
        calls = 0

    followups = []

    def event(cat, **fields):
        if cat == "followup":
            followups.append(fields)

    with tempfile.TemporaryDirectory(dir=ROOT / "tmp") as tmp_out:
        agent = Agent(
            task, files, cfg, "full", NoOpModel(), Path(tmp_out), event,
            runner=replay_runner, variant="v2-lite46",
        )
        v2_checks = sum(1 for ev in events if ev["event"] == "check")
        v2_followups = sum(1 for ev in events if ev["event"] == "followup")
        rejected_invalid = 0
        budget_blocked = 0
        auto_submit_at = None

        for ev in events:
            if agent.done:
                break
            if ev.get("event") != "tool":
                continue
            tool = ev.get("tool")
            args = json.loads(ev.get("args") or "{}")
            if tool in {"edit", "restore"}:
                agent.dispatch(tool, args)
            elif tool == "check":
                try:
                    res = agent.dispatch("check", args)
                    if res.get("qualified") is False or res.get("classification") == INVALID_TEST:
                        rejected_invalid += 1
                    if res.get("auto_submitted") and auto_submit_at is None:
                        auto_submit_at = f"{ev.get('version')} ({agent.checks.runs} checks)"
                except ValueError as exc:
                    if "budget" in str(exc).lower():
                        budget_blocked += 1

        # Counterfactual checks on astroid: if valid unittest_nodes control check had been attempted with budget left
        # and no regression, 4.6 Lite confirms VERIFIED; whereas unfixed/regressed patches must NOT become VERIFIED.
        return {
            "instance_id": name,
            "v2_docker": v2_checks,
            "v2_followups": v2_followups,
            "lite46_docker": agent.checks.runs,
            "rejected_invalid": rejected_invalid,
            "budget_blocked": budget_blocked,
            "lite46_followups": len(followups),
            "status": agent.status(),
            "auto_submitted": agent.done,
            "auto_submit_at": auto_submit_at,
        }


def run_guards():
    # Guard 1: unfixed marshmallow patch with invalid .data probe must NOT submit VERIFIED.
    task, files = load_task(DATA_DIR, "marshmallow-code__marshmallow-1359")
    cfg = {"max_steps": 40, "max_checks": 12, "seconds": 600}

    def bad_runner(_t, patch, kind, body, _sec):
        if ".data" in body:
            return {"status": "fail", "output": 'File "probe.py", line 3, in <module>\nAttributeError: \'dict\' object has no attribute \'data\'', "returncode": 1}
        if kind == "pytest":
            return {"status": "fail" if patch else "pass", "output": "1 failed\nAssertionError: regression" if patch else "76 passed", "returncode": 1 if patch else 0}
        return {"status": "fail", "output": 'File "/testbed/src/marshmallow/schema.py", line 1, in dump\nAssertionError: still wrong', "returncode": 1}

    class NoOpModel:
        calls = 0

    with tempfile.TemporaryDirectory(dir=ROOT / "tmp") as tmp_out:
        agent = Agent(task, files, cfg, "full", NoOpModel(), Path(tmp_out), lambda *a, **k: None, runner=bad_runner, variant="v2-lite46")
        agent.ws.edit("src/marshmallow/schema.py", "class Schema", "class Schema") if False else None
        target_path = next(p for p in files if p.endswith("schema.py"))
        first_def = next(line for line in files[target_path].splitlines() if line.startswith("class Schema"))
        agent.dispatch("edit", {"path": target_path, "old": first_def, "new": first_def + "\n    _lite46_guard_probe = True"})
        r_inv = agent.dispatch("check", {"role": "issue", "kind": "probe", "body": "import marshmallow\nassert marshmallow.__name__.data == 'x'"})
        r_fail = agent.dispatch("check", {"role": "issue", "kind": "probe", "body": "import marshmallow\nassert marshmallow.Schema is None"})
        r_reg = agent.dispatch("check", {"role": "control", "kind": "pytest", "body": "tests/test_fields.py"})
        assert r_inv["classification"] == INVALID_TEST
        assert r_fail["classification"] != INVALID_TEST
        assert r_reg["classification"] == REGRESSION
        assert agent.done is False
        assert agent.status() == "FAILED"
        blocked = agent.dispatch("submit", {})
        assert blocked["action"] == "fix_patch"

    # Guard 2: paired budget check when 1 check remains (blocks orphan base run like astroid check 12).
    with tempfile.TemporaryDirectory(dir=ROOT / "tmp") as b_tmp:
        budget_agent = Agent(task, files, {"max_steps": 40, "max_checks": 1, "seconds": 600}, "full", NoOpModel(),
                             Path(b_tmp), lambda *a, **k: None, runner=bad_runner, variant="v2-lite46")
        budget_agent.dispatch("edit", {"path": target_path, "old": first_def, "new": first_def + "\n    _lite46_guard2 = True"})
        try:
            budget_agent.dispatch("check", {"role": "control", "kind": "pytest", "body": "tests/test_fields.py"})
            assert False, "Expected paired budget guard to block 2-check pair when 1 check remains"
        except ValueError as exc:
            assert "Insufficient check budget" in str(exc)
        assert budget_agent.checks.runs == 0


def main():
    assert RUN_DIR.is_dir(), f"Missing baseline run directory: {RUN_DIR}"
    sha = hashlib.sha256(HYBRID_V2_PATH.read_bytes()).hexdigest().upper()
    print(f"Hybrid V2 SHA-256: {sha}")
    print("\n=== Offline 4.6 Lite Trajectory Replay on Hybrid V2 Dev3 ===")
    rows = []
    for task_dir in sorted(RUN_DIR.iterdir()):
        if (task_dir / "events.jsonl").is_file():
            row = replay_task(task_dir)
            rows.append(row)
            print(
                f"- {row['instance_id']}: V2_docker={row['v2_docker']} -> Lite46_docker={row['lite46_docker']}, "
                f"followups={row['v2_followups']}->{row['lite46_followups']}, "
                f"rejected_invalid={row['rejected_invalid']}, budget_blocked={row['budget_blocked']}, "
                f"status={row['status']}, auto_submitted={row['auto_submitted']}"
            )
    by_id = {r["instance_id"]: r for r in rows}
    assert by_id["pydicom__pydicom-1694"]["rejected_invalid"] >= 3
    assert by_id["pydicom__pydicom-1694"]["lite46_docker"] < by_id["pydicom__pydicom-1694"]["v2_docker"]
    assert by_id["marshmallow-code__marshmallow-1359"]["rejected_invalid"] >= 1
    assert by_id["marshmallow-code__marshmallow-1359"]["status"] == VERIFIED
    assert by_id["marshmallow-code__marshmallow-1359"]["auto_submitted"] is True
    assert by_id["pylint-dev__astroid-1196"]["rejected_invalid"] >= 1
    assert by_id["pylint-dev__astroid-1196"]["lite46_followups"] == 0
    assert by_id["pylint-dev__astroid-1196"]["status"] == VERIFIED
    assert by_id["pylint-dev__astroid-1196"]["auto_submitted"] is True
    assert by_id["pylint-dev__astroid-1196"]["lite46_docker"] < by_id["pylint-dev__astroid-1196"]["v2_docker"]
    run_guards()
    print("\nAll 4.6 Lite replay checks and regression/premature-submit/budget guards passed (0 API calls).")


if __name__ == "__main__":
    main()
