"""Run unmodified mini-SWE-agent (DefaultAgent + swebench.yaml) on DeepSeek Flash for matched baseline comparison."""
import argparse
import json
import os
import subprocess
import sys
import time
import tomllib
import uuid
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

from a7lite.deepseek import Flash, StopRun, fee, rate_period, read_key
from a7lite.responses import PROFILES, ResponsesWire, configure as configure_api, read_api_key, read_proxy_key, resolve_auto_model
from a7lite.workspace import digest, load_task
from a7lite.isolation import POLICY, GIT_MOUNT, bootstrap
from mini_pair import PLAIN, ENHANCED, HEADER, check_task, compatible, folder as run_folder, read
from minisweagent import __version__
from minisweagent.agents.default import DefaultAgent
from minisweagent.config import builtin_config_dir, get_config_from_spec
from minisweagent.environments.docker import DockerEnvironment
from minisweagent.environments.wsl_docker import WslDockerEnvironment
from minisweagent.exceptions import FormatError, InterruptAgentFlow, LimitsExceeded
from minisweagent.models.utils.actions_toolcall import (
    BASH_TOOL,
    format_toolcall_observation_messages,
    parse_toolcall_actions,
)


class MiniWslDockerEnvironment(WslDockerEnvironment):
    """Keep WSL running across model requests and stop inference if the container is lost."""

    def _start_container(self):
        self._wsl_session = subprocess.Popen(
            ["wsl.exe", "-d", self.distribution, "--exec", "/bin/cat"],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            super()._start_container()
        except BaseException:
            self._close_wsl_session()
            raise

    def _close_wsl_session(self):
        session = getattr(self, "_wsl_session", None)
        if session is None:
            return
        self._wsl_session = None
        session.stdin.close()
        try:
            session.wait(timeout=5)
        except subprocess.TimeoutExpired:
            session.kill()
            session.wait()

    def cleanup(self):
        try:
            super().cleanup()
        finally:
            self._close_wsl_session()

    def execute(self, action, cwd="", *, timeout=None):
        result = super().execute(action, cwd, timeout=timeout)
        output = result["output"].strip()
        lost = (
            output.startswith(f"Error response from daemon: No such container: {self.container_id}")
            or output.startswith(f"Error response from daemon: container {self.container_id} is not running")
            or output.startswith("Cannot connect to the Docker daemon")
        )
        if result["returncode"] and lost:
            raise InterruptAgentFlow(
                {"role": "exit", "content": "Docker container unavailable. Stopped inference.",
                 "extra": {"exit_status": "ContainerUnavailable", "submission": ""}}
            )
        return result


class DeepSeekMiniModel:
    """Adapter exposing A7-Lite's DeepSeek Flash client to mini-SWE-agent's DefaultAgent."""

    def __init__(self, key, cfg, cap, observation_template, format_error_template, event=None, transport=None):
        self.cfg, self.cap, self.event = cfg, cap, event
        self.observation_template = observation_template
        self.format_error_template = format_error_template
        self.calls = self.tokens = 0
        self.cost = self.reserved = 0.0
        self.request_limit = cfg["max_steps"] if cfg.get("matched_transport") else None
        self.deadline = time.monotonic() + cfg["seconds"] if cfg.get("matched_transport") else None
        self.wire_api = cfg.get("wire_api") or ("responses" if cfg.get("api_base") else "direct")
        self.wire = ResponsesWire() if self.wire_api == "responses" else None
        headers = {"Authorization": "Bearer " + key}
        if cfg.get("api_profile") == "opencode":
            # OpenCode Go requires a stable per-conversation session id and a
            # non-generic user agent; see https://opencode.ai/docs/console/go/.
            headers["x-opencode-session"] = os.getenv("OPENCODE_SESSION_ID", "").strip() or uuid.uuid4().hex
            headers["User-Agent"] = "a7-lite-mini/1.0"
        self.client = httpx.Client(
            base_url=cfg.get("api_base", "https://api.deepseek.com"),
            trust_env=False,
            transport=transport,
            headers=headers,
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
            "max_tokens": self.cfg["max_output"],
            "stream": False,
        }
        if "temperature" in self.cfg and self.cfg["temperature"] is not None:
            data["temperature"] = self.cfg["temperature"]
        if self.wire_api == "direct":
            data["thinking"] = {"type": "disabled"}
        raw = json.dumps(self.wire.encode(data) if self.wire else data, ensure_ascii=False, separators=(",", ":")).encode()
        maximum = fee({"prompt_tokens": len(raw) + 4096, "completion_tokens": data["max_tokens"]}, self.cfg["peak"])
        if self.deadline is not None:
            try:
                response, period = Flash._request(self, raw, maximum, self.deadline - time.monotonic())
            except StopRun as exc:
                reason = str(exc)
                if reason in {"CostLimit", "StepLimit", "TimeLimit"}:
                    raise LimitsExceeded({"role": "exit", "content": reason,
                                          "extra": {"exit_status": reason, "submission": ""}}) from None
                raise RuntimeError(reason) from None
        else:
            response, period = self._legacy_request(raw, maximum)
        payload = response.json()
        if self.wire:
            payload = self.wire.decode(payload)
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
        ns_calls = [SimpleNamespace(id=tc["id"], function=SimpleNamespace(
            name=tc["function"]["name"], arguments=tc["function"]["arguments"])) for tc in raw_calls]
        try:
            actions = parse_toolcall_actions(ns_calls, format_error_template=self.format_error_template,
                                             template_kwargs={"finish_reason": choice.get("finish_reason")})
        except FormatError as exc:
            exc.messages[0]["extra"].update({"cost": cost, "response": payload})
            raise
        return {"role": "assistant", "content": msg.get("content") or "",
                **({"tool_calls": raw_calls} if raw_calls else {}),
                "extra": {"actions": actions, "cost": cost, "response": payload, "timestamp": time.time()}}

    def _legacy_request(self, raw, maximum):
        period = rate_period(datetime.now(timezone(timedelta(hours=8))))
        if self.reserved + maximum > self.cap:
            raise LimitsExceeded({"role": "exit", "content": "CostLimit",
                                  "extra": {"exit_status": "CostLimit", "submission": ""}})
        self.calls += 1
        self.reserved += maximum
        transient = {429, 500, 502, 503, 504}
        label = (
            "SophNet" if self.cfg.get("api_profile") == "sophnet"
            else "OpenCode" if self.cfg.get("api_profile") == "opencode"
            else ("Sub2API" if self.wire else "DeepSeek")
        )
        for attempt in range(5):
            last = attempt == 4
            try:
                response = self.client.post("responses" if self.wire else "chat/completions", content=raw,
                                            headers={"Content-Type": "application/json"}, timeout=75)
            except httpx.HTTPError as exc:
                if last:
                    raise RuntimeError("ProviderNetworkError " + type(exc).__name__) from None
                time.sleep(min(30, 4 * 2 ** attempt))
                continue
            if response.status_code == 200:
                break
            if response.status_code not in transient or last:
                raise RuntimeError(f"{label} HTTP {response.status_code}")
            time.sleep(min(60, 5 * 2 ** attempt))
        return response, period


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


def prepare_navigation(files, issue):
    from a7lite.navigation.context import Navigation
    from a7lite.navigation.hybrid_v2 import initial
    start = time.monotonic()
    hits, extra, text = initial(Navigation(files), issue)
    return dict(text=text, hits=hits[:3], supplemental=extra, local_candidates=hits,
                seconds=round(time.monotonic()-start, 3))


def configure_prompt(agent_cfg, navigation):
    if not navigation or not navigation["text"]:
        return {}
    marker = "</pr_description>"
    template = agent_cfg["instance_template"]
    if template.count(marker) != 1:
        raise ValueError("Unknown mini instance template")
    agent_cfg["instance_template"] = template.replace(marker, marker+"{{navigation}}")
    return {"navigation": HEADER+navigation["text"]}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--live", action="store_true", help="enable paid inference for mini-SWE baseline")
    p.add_argument("--api-provider", choices=PROFILES, default="direct")
    p.add_argument("--model", default="", help="override configured model id")
    p.add_argument("--hybrid-v2", action="store_true", help="only add offline initial hints to mini")
    p.add_argument("--baseline", help="match settings and inputs of this prior plain mini run")
    p.add_argument("--task", help="one Dev instance id")
    p.add_argument("--tasks", default="", help="comma-separated Dev instance ids")
    p.add_argument("--all-dev", action="store_true", help="use all tasks present in --data")
    p.add_argument("--step-limit", type=int, default=0, help="override step_limit (default: cfg max_steps)")
    p.add_argument("--matched-transport", action="store_true", help="count HTTP retries using the Algo request policy")
    p.add_argument("--batch-cny", type=float, default=0.0, help="override batch_cny from config")
    p.add_argument("--data", type=Path, default=ROOT.parent / "benchmark-dev")
    p.add_argument("--dataset-split", choices=["dev", "test"], default="dev")
    args = p.parse_args()

    cfg = tomllib.loads((ROOT / "configs/dev.toml").read_text(encoding="utf-8"))
    configure_api(ROOT, cfg, args.api_provider)
    if args.model:
        cfg["model"] = args.model
    if args.batch_cny > 0:
        cfg["batch_cny"] = args.batch_cny
    step_limit = args.step_limit if args.step_limit > 0 else cfg["max_steps"]
    if args.matched_transport:
        cfg.update(max_steps=step_limit, matched_transport=True)
    ids = resolve_ids(cfg, args.data, args.task, args.tasks, args.all_dev)
    specs = get_config_from_spec(str(builtin_config_dir / "benchmarks/swebench.yaml"))
    variant = ENHANCED if args.hybrid_v2 else PLAIN
    settings = dict(profile="mini", variant=variant, step_limit=step_limit, ids=ids, config=cfg,
                    isolation=POLICY, dataset_split=args.dataset_split)
    print("Model:", cfg["model"], "Provider:", args.api_provider, "Pricing:", cfg.get("pricing", "direct"))
    if not ids or len(ids) != len(set(ids)):
        p.error("Supply unique task IDs")
    if args.baseline:
        if not args.hybrid_v2:
            p.error("--baseline requires --hybrid-v2")
        base = run_folder(args.baseline)
        compatible(read(base/"settings.json"), settings)
        for name in ids:
            task, _ = load_task(args.data, name)
            check_task(base, task, specs["agent"], __version__)
        settings["baseline"] = args.baseline
        print("Matched mini settings, templates and task trees:", args.baseline)
    if not args.live:
        print("Offline mini preflight:", variant)
        print("Model:", cfg["model"], "step_limit:", step_limit, "tasks:", len(ids), "batch_cny:", cfg["batch_cny"])
        for name in ids:
            task, files = load_task(args.data, name)
            print(name, len(files), "files", task["tree"])
            if args.hybrid_v2:
                hints = prepare_navigation(files, task["problem_statement"])
                print(hints["text"])
        return 0

    key = read_api_key(ROOT, cfg) if cfg.get("api_base") else read_key(ROOT)
    if cfg.get("api_base") and (not cfg.get("model") or cfg.get("model").lower() == "auto"):
        chosen, available = resolve_auto_model(cfg, key)
        settings["config"]["model"] = chosen
        print(f"Auto-selected model: {chosen} (from {len(available)} permitted models)", flush=True)
    folder = ROOT / "runs" / (datetime.now().strftime("%Y%m%d-%H%M%S-%f") + "-mini")
    folder.mkdir(parents=True, exist_ok=False)
    print("Run:", folder, flush=True)
    dump(folder / "settings.json", settings)

    used = total = 0.0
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
            row = dict(event=category, elapsed=round(time.monotonic() - start, 3), **fields)
            with (dest / "events.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False).replace(key, "[redacted]") + "\n")

        agent_cfg = dict(specs["agent"])
        hints = prepare_navigation(files, task["problem_statement"]) if args.hybrid_v2 else None
        kwargs = configure_prompt(agent_cfg, hints)
        if hints is not None:
            dump(dest/"navigation.json", hints)
        agent_cfg.update(
            step_limit=step_limit,
            cost_limit=cap,
            wall_time_limit_seconds=cfg["seconds"],
            output_path=dest / "trajectory.json",
        )
        run_args = ["--rm", "--network=none", "--memory=3g", "--cpus=2", "--pids-limit=256", *GIT_MOUNT]
        if os.name == "nt":
            env = MiniWslDockerEnvironment(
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
            check = env.execute({"command": bootstrap(task, args.data)})
            if check["returncode"] or "A7_TREE_ISOLATED" not in check["output"]:
                raise RuntimeError("Container checkout mismatch: " + check["output"][-300:])
            if args.matched_transport:
                model.deadline = time.monotonic() + cfg["seconds"]
            agent = DefaultAgent(model, env, **agent_cfg)
            result = agent.run(task["problem_statement"], **kwargs)
            exit_status = result.get("exit_status", "Unknown")
            patch = result.get("submission", "")
            if not patch.strip() and exit_status != "ContainerUnavailable":
                try:
                    diff_out = env.execute({"command": "git diff"})
                except InterruptAgentFlow as exc:
                    exit_status = exc.messages[-1].get("extra", {}).get("exit_status", "Error")
                else:
                    if diff_out["returncode"] == 0 and diff_out["output"].strip():
                        patch = diff_out["output"]
        finally:
            model.close()
            env.cleanup()

        used += model.reserved
        total += model.cost
        summary = {
            "instance_id": name,
            "variant": variant,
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
        model_tag = "mini-swe-flash-hybrid-v2" if args.hybrid_v2 else "mini-swe-flash"
        pred = {"instance_id": name, "model_name_or_path": model_tag, "model_patch": patch}
        with (folder / "predictions.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(pred) + "\n")
        print(json.dumps(summary), flush=True)
        if exit_status == "ContainerUnavailable":
            print("Docker container unavailable. Batch stopped. Treat this run as incomplete.", flush=True)
            return 2
    if len(summaries) != len(ids):
        print("Incomplete run. Do not compare partial results.")
        return 2
    print(f"Next: .\\a7.ps1 grade -RunName {folder.name}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
