"""Run the upstream SWE-agent with the same SophNet transport and budget as Algo."""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time
import tomllib
from unittest.mock import patch as override

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from run import dump, resolve_ids
from a7lite.deepseek import Flash, StopRun
from a7lite.isolation import GIT_MOUNT, POLICY, bootstrap
from a7lite.responses import configure, read_api_key
from a7lite.workspace import load_task


def run_swe(task, dest, cfg, model, usage, data):
    upstream_root = ROOT.parent / "SWE-agent"
    os.environ.update(SWE_AGENT_CONFIG_ROOT=str(upstream_root), SWE_AGENT_CONFIG_DIR=str(upstream_root / "config"),
                      SWE_AGENT_TOOLS_DIR=str(upstream_root / "tools"), SWE_AGENT_TRAJECTORY_DIR=str(ROOT / "tmp"))
    if str(upstream_root) not in sys.path:
        sys.path.insert(0, str(upstream_root))
    import yaml
    from sweagent.agent.models import LiteLLMModel
    from sweagent.exceptions import InstanceCallLimitExceededError, InstanceCostLimitExceededError
    from sweagent.run.batch_instances import DockerDeploymentConfig, SimpleBatchInstance
    from sweagent.run.run_single import RunSingle, RunSingleConfig

    deadline = None

    def query(upstream, messages, n=None, temperature=None):
        # SWE-agent still owns its stock history, tool schema, parser and submit review.
        nonlocal deadline
        if deadline is None:
            deadline = time.monotonic() + cfg["seconds"]
        messages = [{key: value for key, value in message.items()
                     if key not in {"cache_control", "thinking_blocks"}} for message in messages]
        tools = upstream.tools.tools if upstream.tools.use_function_calling else []
        try:
            reply = model.query(messages, tools, deadline - time.monotonic())
        except StopRun as exc:
            if str(exc) == "CostLimit":
                raise InstanceCostLimitExceededError(str(exc)) from None
            raise InstanceCallLimitExceededError(str(exc)) from None
        upstream._update_stats(input_tokens=usage[-1]["prompt_tokens"],
                               output_tokens=usage[-1]["completion_tokens"], cost=0)
        return [{"message": reply["content"], "tool_calls": reply.get("tool_calls", [])}]

    agent = yaml.safe_load((upstream_root / "config/default.yaml").read_text(encoding="utf-8"))["agent"]
    agent["model"] = dict(name="openai/" + cfg["model"], per_instance_cost_limit=0, total_cost_limit=0,
                          per_instance_call_limit=0, max_input_tokens=0, max_output_tokens=cfg["max_output"],
                          retry={"retries": 1})
    agent["tools"].update(execution_timeout=60, total_execution_timeout=cfg["seconds"])
    item = SimpleBatchInstance(image_name=task["image"], problem_statement=task["problem_statement"],
                               instance_id=task["instance_id"], repo_name="testbed", base_commit=task["base_commit"])
    instance = item.to_full_batch_instance(DockerDeploymentConfig(
        image=task["image"], pull="never", docker_args=["--memory=3g", "--cpus=2", "--pids-limit=256", *GIT_MOUNT],
    ))
    instance.env.repo.reset = False
    instance.env.post_startup_commands = ["bash -c " + shlex.quote(bootstrap(task, data)), "cd /testbed"]
    config = RunSingleConfig(env=instance.env, agent=agent, problem_statement=instance.problem_statement,
                             output_dir=dest)
    with override.object(LiteLLMModel, "_single_query", query):
        runner = RunSingle.from_config(config)
        try:
            runner.run()
        except BaseException:
            runner.env.close()
            raise
    raw = json.loads((dest / task["instance_id"] / (task["instance_id"] + ".traj")).read_text(encoding="utf-8"))
    return raw["info"], raw["trajectory"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tasks", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--step-limit", type=int, default=40)
    parser.add_argument("--batch-cny", type=float, default=5)
    parser.add_argument("--data", type=Path, default=ROOT.parent / "benchmark-dev")
    parser.add_argument("--dataset-split", choices=["dev", "test"], default="dev")
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    if args.model.lower() == "auto" or args.step_limit < 1 or args.batch_cny <= 0:
        parser.error("Use a pinned SophNet model and positive limits")
    cfg = tomllib.loads((ROOT / "configs/dev.toml").read_text(encoding="utf-8"))
    configure(ROOT, cfg, "sophnet")
    cfg.update(model=args.model, max_steps=args.step_limit, batch_cny=args.batch_cny)
    ids = resolve_ids(cfg, args.data, tasks=args.tasks)
    if not ids or len(ids) != len(set(ids)):
        parser.error("Supply unique task IDs")
    tasks = [load_task(args.data, name)[0] for name in ids]
    print(f"SWE-agent / SophNet {cfg['model']} / {len(ids)} tasks / {cfg['max_steps']} requests / {cfg['seconds']} s")
    for task in tasks:
        print(task["instance_id"], task["base_commit"], task["image"])
    if not args.live:
        return 0

    for task in tasks:
        subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", task["image"]], check=True)
    key = read_api_key(ROOT, cfg)
    folder = ROOT / "runs" / (datetime.now().strftime("%Y%m%d-%H%M%S-%f") + "-swe")
    folder.mkdir(parents=True)
    print("Run:", folder, flush=True)
    dump(folder / "settings.json", dict(profile="swe", variant="swe-agent", ids=ids, config=cfg,
                                         dataset_split=args.dataset_split, isolation=POLICY,
                                         runtime="upstream-swe-rex"))
    reserved, spent, results = 0.0, 0.0, []
    for task in tasks:
        cap = min(cfg["per_issue_cny"], args.batch_cny - reserved)
        if cap <= 0:
            break
        name = task["instance_id"]
        dest = folder / name
        dest.mkdir()
        dump(dest / "task.json", task)
        start, usage, last_api_error = time.monotonic(), [], []

        def event(category, **fields):
            if category == "usage":
                usage.append(fields["usage"])
            if category == "api_attempt_failed" and not fields.get("retry"):
                last_api_error.append(fields["reason"])
            with (dest / "events.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(dict(event=category, **fields)).replace(key, "[redacted]") + "\n")

        model = Flash(key, cfg, cap, event)
        try:
            info, trace = run_swe(task, dest, cfg, model, usage, args.data)
        finally:
            model.close()
        submission = info.get("submission") or ""
        (dest / "final.diff").write_text(submission, encoding="utf-8", newline="\n")
        result = dict(instance_id=name, exit=info.get("exit_status") or "Unknown", verification="NONE",
                      calls=model.calls, tool_calls=sum(bool(step.get("action")) for step in trace),
                      seconds=time.monotonic() - start, estimated_cny=model.cost, tokens=model.tokens,
                      sha256=hashlib.sha256(submission.encode()).hexdigest())
        dump(dest / "summary.json", result)
        reserved += model.reserved
        spent += model.cost
        results.append(result)
        dump(folder / "summary.json", dict(results=results, estimated_cny=spent, peak_reserved_cny=reserved))
        with (folder / "predictions.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(instance_id=name, model_name_or_path="swe-agent-sophnet",
                                         model_patch=submission)) + "\n")
        if last_api_error:
            print("Stopped:", last_api_error[-1], flush=True)
            return 2
    return 0 if len(results) == len(ids) else 2


if __name__ == "__main__":
    raise SystemExit(main())
