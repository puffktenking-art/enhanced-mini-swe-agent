"""Run from A7-Lite with Python 3.11+. No paid requests without --live."""
import argparse
import json
import sys
import time
import tomllib
from functools import partial
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
from a7lite.agent import Agent
from a7lite.issue.brief import brief
from a7lite.issue.parser import parse
from a7lite.deepseek import Flash, read_key
from a7lite.responses import PROFILES, configure as configure_api, read_api_key, read_proxy_key, resolve_auto_model
from a7lite.features import ARMS, resolve as resolve_features
from a7lite.workspace import load_task
from a7lite.isolation import POLICY
from a7lite.verification import docker_run
from a7lite.algo import PersistentRunner


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def resolve_ids(cfg, data_dir, task=None, tasks="", all_dev=False):
    if task:
        return [task]
    if tasks:
        return [t.strip() for t in tasks.split(",") if t.strip()]
    if all_dev:
        return sorted(
            p.name for p in Path(data_dir).iterdir()
            if p.is_dir() and (p / "task.json").is_file() and (p / "repo").is_dir()
        )
    return list(cfg["dev"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="enable paid inference for selected Dev tasks")
    parser.add_argument("--api-provider", choices=PROFILES, default="direct")
    parser.add_argument("--model", default="", help="override configured model id")
    parser.add_argument("--profile", choices=["basic", "search", "loop", "full"], default="full")
    parser.add_argument("--variant", choices=list(ARMS), default="full")
    parser.add_argument("--enable", default="", help="comma-separated modules or groups to enable")
    parser.add_argument("--disable", default="", help="comma-separated modules or groups to disable")
    parser.add_argument("--task", help="one Dev instance id")
    parser.add_argument("--tasks", default="", help="comma-separated Dev instance ids")
    parser.add_argument("--all-dev", action="store_true", help="use all tasks present in --data")
    parser.add_argument("--max-checks", type=int, default=0, help="override max_checks from config")
    parser.add_argument("--step-limit", type=int, default=0, help="override the model request cap")
    parser.add_argument("--batch-cny", type=float, default=0.0, help="override batch_cny from config")
    parser.add_argument("--data", type=Path, default=ROOT.parent / "benchmark-dev")
    parser.add_argument("--dataset-split", choices=["dev", "test"], default="dev")
    args = parser.parse_args()
    enabled = sorted(resolve_features(args.variant, args.profile, args.enable, args.disable))
    cfg = tomllib.loads((ROOT / "configs/dev.toml").read_text(encoding="utf-8"))
    configure_api(ROOT, cfg, args.api_provider)
    if args.model:
        cfg["model"] = args.model
    if args.max_checks > 0:
        cfg["max_checks"] = args.max_checks
    lean = "lean" in enabled
    if lean:
        cfg.update(max_steps=min(cfg["max_steps"], 22), max_checks=min(cfg["max_checks"], 8),
                   retry_transient=True)
    if "balance" in enabled:
        cfg.update(repair_requests=3, repair_checks=3)
    if args.step_limit > 0:
        cfg["max_steps"] = args.step_limit
    if args.batch_cny > 0:
        cfg["batch_cny"] = args.batch_cny
    ids = resolve_ids(cfg, args.data, args.task, args.tasks, args.all_dev)
    print("Model:", cfg["model"], "Provider:", args.api_provider, "Pricing:", cfg.get("pricing", "direct"))
    if not args.live:
        print("Offline preflight. Use --live for paid inference.")
        print("Profile:", args.profile, "Variant:", args.variant, "Enabled:", enabled)
        print("Tasks:", len(ids), "max_requests:", cfg["max_steps"], "max_checks:", cfg["max_checks"],
              "wall_seconds:", cfg["seconds"], "per_issue_cny:", cfg["per_issue_cny"], "batch_cny:", cfg["batch_cny"])
        if lean:
            print("max_requests:", cfg["max_steps"], "(retries included)")
        if "balance" in enabled:
            print("Evidence-triggered reserve: +3 requests and +3 container checks, at most once")
        for name in ids:
            task, files = load_task(args.data, name)
            print(name, len(files), "files", task["tree"])
            if "a_lite" in enabled:
                print(brief(parse(task["problem_statement"])))
        return
    key = read_api_key(ROOT, cfg) if cfg.get("api_base") else read_key(ROOT)
    if cfg.get("api_base") and (not cfg.get("model") or cfg.get("model").lower() == "auto"):
        chosen, available = resolve_auto_model(cfg, key)
        print(f"Auto-selected model: {chosen} (from {len(available)} permitted models)", flush=True)
    folder = ROOT / "runs" / (datetime.now().strftime("%Y%m%d-%H%M%S-%f") + "-" + args.profile)
    folder.mkdir(parents=True, exist_ok=False)
    print("Run:", folder, flush=True)
    dump(folder / "settings.json", {
        "profile": args.profile, "variant": args.variant, "enabled": enabled, "ids": ids, "config": cfg,
        "isolation": POLICY, "dataset_split": args.dataset_split,
    })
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
        algo_runner = PersistentRunner(args.data) if "algo" in enabled else None
        try:
            runner = algo_runner if algo_runner is not None else partial(docker_run, data=args.data, **({"lean": True} if lean else {}))
            agent = Agent(task, files, cfg, args.profile, model, dest, event, runner=runner,
                          variant=args.variant, enable=args.enable, disable=args.disable)
            patch, summary = agent.run()
        finally:
            if algo_runner is not None:
                algo_runner.close()
            model.close()
        used += model.reserved
        total += model.cost
        summary.update(instance_id=name, estimated_cny=round(model.cost, 8), peak_reserved_cny=round(model.reserved, 8),
                       tokens=model.tokens)
        dump(dest / "summary.json", summary)
        summaries.append(summary)
        dump(folder / "summary.json", dict(results=summaries, estimated_cny=total, peak_reserved_cny=used))
        (dest / "final.diff").write_text(patch, encoding="utf-8", newline="\n")
        pred = {"instance_id": name, "model_name_or_path": f"a7lite-{args.profile}-{args.variant}-flash",
                "model_patch": patch}
        with (folder / "predictions.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(pred) + "\n")
        print(json.dumps(summary), flush=True)
        if summary["exit"].startswith(("DeepSeek HTTP", "Sub2API HTTP", "OpenCode HTTP", "SophNet HTTP", "Provider", "EnvironmentError")):
            print("Stopped to avoid wasting requests. Check the trace.", flush=True)
            return 2
    return 0 if len(summaries) == len(ids) else 2


if __name__ == "__main__":
    raise SystemExit(main())
