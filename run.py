"""Run from A7-Lite with Python 3.11+. No paid requests without --live."""
import argparse
import json
import sys
import time
import tomllib
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
from a7lite.agent import Agent
from a7lite.deepseek import Flash, read_key
from a7lite.workspace import load_task


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="bill DeepSeek for selected Dev tasks")
    parser.add_argument("--profile", choices=["basic", "search", "loop", "full"], default="full")
    parser.add_argument("--task", help="one Dev instance id")
    parser.add_argument("--data", type=Path, default=ROOT.parent / "benchmark-dev")
    args = parser.parse_args()
    cfg = tomllib.loads((ROOT / "configs/dev.toml").read_text(encoding="utf-8"))
    ids = [args.task] if args.task else cfg["dev"]
    if not args.live:
        print("Offline preflight. Use --live for paid inference.")
        for name in ids:
            task, files = load_task(args.data, name)
            print(name, len(files), "files", task["tree"])
        return
    key = read_key(ROOT)
    folder = ROOT / "runs" / (datetime.now().strftime("%Y%m%d-%H%M%S-%f") + "-" + args.profile)
    folder.mkdir(parents=True, exist_ok=False)
    print("Run:", folder, flush=True)
    dump(folder / "settings.json", {"profile": args.profile, "ids": ids, "config": cfg})
    used, total = 0.0, 0.0
    summaries = []
    for name in ids:
        cap = min(cfg["per_issue_cny"], cfg["batch_cny"] - used)
        if cap <= 0:
            break
        task, files = load_task(args.data, name)
        dest = folder / name
        dest.mkdir()
        dump(dest / "task.json", task)
        start = time.monotonic()

        def event(category, **fields):
            row = dict(event=category, elapsed=round(time.monotonic()-start, 3), **fields)
            with (dest / "events.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False).replace(key, "[redacted]") + "\n")
            if category in {"tool", "review", "fallback"}:
                print(name, row["elapsed"], fields.get("tool", category), fields.get("version", ""),
                      fields.get("status", ""), flush=True)

        model = Flash(key, cfg, cap, event)
        try:
            agent = Agent(task, files, cfg, args.profile, model, dest, event)
            patch, summary = agent.run()
        finally:
            model.close()
        used += model.reserved
        total += model.cost
        summary.update(instance_id=name, estimated_cny=round(model.cost, 8), peak_reserved_cny=round(model.reserved, 8),
                       tokens=model.tokens)
        dump(dest / "summary.json", summary)
        summaries.append(summary)
        dump(folder / "summary.json", dict(results=summaries, estimated_cny=total, peak_reserved_cny=used))
        (dest / "final.diff").write_text(patch, encoding="utf-8", newline="\n")
        pred = {"instance_id": name, "model_name_or_path": "a7lite-" + args.profile + "-flash", "model_patch": patch}
        with (folder / "predictions.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(pred) + "\n")
        print(json.dumps(summary), flush=True)
        if summary["exit"].startswith(("DeepSeek HTTP", "Provider", "EnvironmentError")):
            print("Stopped to avoid wasting requests. Check the trace.", flush=True)
            return 2
    return 0 if len(summaries) == len(ids) else 2


if __name__ == "__main__":
    raise SystemExit(main())
