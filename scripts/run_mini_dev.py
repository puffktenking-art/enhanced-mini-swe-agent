"""Run unmodified mini-SWE-agent (DefaultAgent + swebench.yaml) on DeepSeek Flash for matched baseline comparison."""
import argparse
import json
import os
import sys
import time
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import httpx

ROOT = Path(__file__).resolve().parents[1]
MINI_SRC = ROOT.parent / "mini-swe-agent" / "src"
os.environ.setdefault("MSWEA_SILENT_STARTUP", "1")
os.environ.setdefault("MSWEA_GLOBAL_CONFIG_DIR", str(ROOT.parent / "config" / "mini-swe-agent"))
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(MINI_SRC))

from a7lite.deepseek import fee, rate_period, read_key
from a7lite.workspace import digest, load_task
from minisweagent.agents.default import DefaultAgent
from minisweagent.config import builtin_config_dir, get_config_from_spec
from minisweagent.environments.docker import DockerEnvironment
from minisweagent.environments.wsl_docker import WslDockerEnvironment
from minisweagent.exceptions import FormatError, LimitsExceeded
from minisweagent.models.utils.actions_toolcall import (
    BASH_TOOL,
    format_toolcall_observation_messages,
    parse_toolcall_actions,
)


class DeepSeekMiniModel:
    """Adapter exposing A7-Lite's DeepSeek Flash client to mini-SWE-agent's DefaultAgent."""

    def __init__(self, key, cfg, cap, observation_template, format_error_template, event=None, transport=None):
        self.cfg, self.cap, self.event = cfg, cap, event
        self.observation_template = observation_template
        self.format_error_template = format_error_template
        self.calls = self.tokens = 0
        self.cost = self.reserved = 0.0
        self.client = httpx.Client(
            base_url="https://api.deepseek.com",
            trust_env=False,
            transport=transport,
            headers={"Authorization": "Bearer " + key},
        )

    def close(self):
        self.client.close()

    def get_template_vars(self, **kwargs):
        return {"model_name": self.cfg["model"]}

    def format_message(self, **kwargs):
        return dict(kwargs)

    def format_observation_messages(self, message, outputs, template_vars=None):
        return format_toolcall_observation_messages(
            actions=message.get("extra", {}).get("actions", []),
            outputs=outputs,
            observation_template=self.observation_template,
            template_vars=template_vars,
        )

    def serialize(self):
        return {"info": {"config": {"model": {"model_name": self.cfg["model"], "thinking": "disabled"}}}}

    def query(self, messages, **kwargs):
        prepared = [{k: v for k, v in msg.items() if k != "extra"} for msg in messages]
        data = {
            "model": self.cfg["model"],
            "messages": prepared,
            "tools": [BASH_TOOL],
            "tool_choice": "auto",
            "thinking": {"type": "disabled"},
            "max_tokens": self.cfg["max_output"],
            "stream": False,
        }
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
        period = rate_period(datetime.now(timezone(timedelta(hours=8))))
        maximum = fee({"prompt_tokens": len(raw) + 4096, "completion_tokens": data["max_tokens"]}, self.cfg["peak"])
        if self.reserved + maximum > self.cap:
            raise LimitsExceeded({"role": "exit", "content": "CostLimit",
                                  "extra": {"exit_status": "CostLimit", "submission": ""}})
        self.calls += 1
        self.reserved += maximum
        try:
            response = self.client.post("/chat/completions", content=raw,
                                        headers={"Content-Type": "application/json"}, timeout=75)
        except httpx.HTTPError as exc:
            raise RuntimeError("ProviderNetworkError " + type(exc).__name__) from None
        if response.status_code != 200:
            raise RuntimeError(f"DeepSeek HTTP {response.status_code}")
        payload = response.json()
        usage = payload["usage"]
        cost = fee(usage, self.cfg[period])
        peak = fee(usage, self.cfg["peak"])
        self.cost += cost
        self.reserved += peak - maximum
        self.tokens += usage["prompt_tokens"] + usage["completion_tokens"]
        if self.event:
            self.event("usage", call=self.calls, model=payload.get("model"), period=period,
                       usage=usage, estimated_cny=cost, peak_cny=peak)
        choice = payload["choices"][0]
        msg = choice["message"]
        raw_calls = msg.get("tool_calls") or []
        ns_calls = [
            SimpleNamespace(
                id=tc["id"],
                function=SimpleNamespace(name=tc["function"]["name"], arguments=tc["function"]["arguments"]),
            )
            for tc in raw_calls
        ]
        try:
            actions = parse_toolcall_actions(
                ns_calls,
                format_error_template=self.format_error_template,
                template_kwargs={"finish_reason": choice.get("finish_reason")},
            )
        except FormatError as exc:
            exc.messages[0]["extra"].update({"cost": cost, "response": payload})
            raise
        out = {
            "role": "assistant",
            "content": msg.get("content") or "",
            **({"tool_calls": raw_calls} if raw_calls else {}),
            "extra": {"actions": actions, "cost": cost, "response": payload, "timestamp": time.time()},
        }
        return out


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


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--live", action="store_true", help="bill DeepSeek for mini-SWE baseline")
    p.add_argument("--task", help="one Dev instance id")
    p.add_argument("--tasks", default="", help="comma-separated Dev instance ids")
    p.add_argument("--all-dev", action="store_true", help="use all tasks present in --data")
    p.add_argument("--step-limit", type=int, default=0, help="override step_limit (default: cfg max_steps)")
    p.add_argument("--batch-cny", type=float, default=0.0, help="override batch_cny from config")
    p.add_argument("--data", type=Path, default=ROOT.parent / "benchmark-dev")
    args = p.parse_args()

    cfg = tomllib.loads((ROOT / "configs/dev.toml").read_text(encoding="utf-8"))
    if args.batch_cny > 0:
        cfg["batch_cny"] = args.batch_cny
    step_limit = args.step_limit if args.step_limit > 0 else cfg["max_steps"]
    ids = resolve_ids(cfg, args.data, args.task, args.tasks, args.all_dev)
    if not args.live:
        print("Offline preflight (mini-SWE-agent baseline). Use --live for paid inference.")
        print("Model:", cfg["model"], "step_limit:", step_limit, "tasks:", len(ids), "batch_cny:", cfg["batch_cny"])
        for name in ids:
            task, files = load_task(args.data, name)
            print(name, len(files), "files", task["tree"])
        return 0

    key = read_key(ROOT)
    specs = get_config_from_spec(str(builtin_config_dir / "benchmarks/swebench.yaml"))
    folder = ROOT / "runs" / (datetime.now().strftime("%Y%m%d-%H%M%S-%f") + "-mini")
    folder.mkdir(parents=True, exist_ok=False)
    print("Run:", folder, flush=True)
    dump(folder / "settings.json", {
        "profile": "mini", "variant": "mini-swe-agent", "step_limit": step_limit,
        "ids": ids, "config": cfg,
    })

    used = total = 0.0
    summaries = []
    for name in ids:
        cap = min(cfg["per_issue_cny"], cfg["batch_cny"] - used)
        if cap <= 0:
            break
        task, _ = load_task(args.data, name)
        dest = folder / name
        dest.mkdir()
        dump(dest / "task.json", task)
        start = time.monotonic()

        def event(category, **fields):
            row = dict(event=category, elapsed=round(time.monotonic() - start, 3), **fields)
            with (dest / "events.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False).replace(key, "[redacted]") + "\n")

        agent_cfg = dict(specs["agent"])
        agent_cfg.update(
            step_limit=step_limit,
            cost_limit=cap,
            wall_time_limit_seconds=cfg["seconds"],
            output_path=dest / "trajectory.json",
        )
        run_args = ["--rm", "--network=none", "--memory=3g", "--cpus=2", "--pids-limit=256"]
        if os.name == "nt":
            env = WslDockerEnvironment(
                distribution="docker-d", image=task["image"], cwd="/testbed",
                env=specs["environment"]["env"], timeout=60, run_args=run_args,
            )
        else:
            env = DockerEnvironment(
                image=task["image"], cwd="/testbed", env=specs["environment"]["env"],
                timeout=60, run_args=["--pull=never", *run_args],
            )
        model = DeepSeekMiniModel(
            key, cfg, cap,
            specs["model"]["observation_template"],
            specs["model"]["format_error_template"],
            event=event,
        )
        patch = ""
        exit_status = "Error"
        try:
            check = env.execute({
                "command": f"test \"$(git rev-parse 'HEAD^{{tree}}')\" = '{task['tree']}' && git diff --quiet HEAD --"
            })
            if check["returncode"]:
                raise RuntimeError("Container checkout mismatch: " + check["output"][-300:])
            agent = DefaultAgent(model, env, **agent_cfg)
            result = agent.run(task["problem_statement"])
            exit_status = result.get("exit_status", "Unknown")
            patch = result.get("submission", "")
            if not patch.strip():
                diff_out = env.execute({"command": "git diff"})
                if diff_out["returncode"] == 0 and diff_out["output"].strip():
                    patch = diff_out["output"]
        finally:
            model.close()
            env.cleanup()

        used += model.reserved
        total += model.cost
        summary = {
            "instance_id": name,
            "variant": "mini-swe-agent",
            "exit": exit_status,
            "verification": "NONE",
            "selected": "container",
            "sha256": digest(patch),
            "patch_bytes": len(patch.encode()),
            "calls": model.calls,
            "tool_calls": model.calls,
            "test_executions": 0,
            "seconds": round(time.monotonic() - start, 2),
            "estimated_cny": round(model.cost, 8),
            "peak_reserved_cny": round(model.reserved, 8),
            "tokens": model.tokens,
        }
        dump(dest / "summary.json", summary)
        summaries.append(summary)
        dump(folder / "summary.json", dict(results=summaries, estimated_cny=total, peak_reserved_cny=used))
        (dest / "final.diff").write_text(patch, encoding="utf-8", newline="\n")
        pred = {"instance_id": name, "model_name_or_path": "mini-swe-flash", "model_patch": patch}
        with (folder / "predictions.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(pred) + "\n")
        print(json.dumps(summary), flush=True)
    return 0 if len(summaries) == len(ids) else 2


if __name__ == "__main__":
    raise SystemExit(main())
