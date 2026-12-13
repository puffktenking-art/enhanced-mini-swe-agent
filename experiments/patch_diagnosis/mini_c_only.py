"""Run the native mini agent with only C's patch, diagnostics and versioning modules."""

import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

import typer

from minisweagent.config import get_config_from_spec
from minisweagent.enhanced.events import EventLog
from minisweagent.enhanced.patch.mini_agent import FeedbackOptions, MemberCAgent
from minisweagent.enhanced.versioning.manager import VersionManager
from minisweagent.environments.docker import DockerEnvironment
from minisweagent.models import get_model
from minisweagent.run.benchmarks.swebench import DEFAULT_CONFIG_FILE as BASE_CONFIG
from minisweagent.run.benchmarks.swebench import get_sb_environment, get_swebench_docker_image_name
from minisweagent.utils.serialize import recursive_merge

PROJECT = Path(__file__).resolve().parents[2]
SOURCE = PROJECT / "src/minisweagent"
MODEL = "openai/gpt-5.4-mini-2026-03-17"


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def configuration(*, seed: int = 7, feedback: FeedbackOptions = FeedbackOptions()) -> dict:
    """Build a serializable B4 configuration, with optional feedback overrides."""
    checkout = (SOURCE / "enhanced/testing/public_checkout.sh").read_text(encoding="utf-8")
    return recursive_merge(get_config_from_spec(BASE_CONFIG), {
        "agent": {"cost_limit": 0.25, "feedback": asdict(feedback)},
        "environment": {"timeout": 120, "run_args": [
            "--rm", "--pull=never", "--platform=linux/amd64", "--network=none", "--cap-drop=ALL",
            "--security-opt=no-new-privileges", "--memory=3g", "--cpus=2", "--pids-limit=256",
        ]},
        "run": {"env_startup_command": "base={{ base_commit }}\n" + checkout},
        "model": {"model_name": MODEL, "cost_tracking": "default", "model_kwargs": {
            "api_base": "https://api.openai.com/v1", "temperature": 0, "seed": seed, "reasoning_effort": "none",
            "max_completion_tokens": 1536, "timeout": 120, "num_retries": 0, "store": False,
        }},
    })


def verify_isolation() -> None:
    for package in ("issue", "testing", "repair", "repository", "retrieval", "controller", "repair_session"):
        if "minisweagent.enhanced." + package in sys.modules:
            raise RuntimeError(f"Unexpected enhanced module: {package}")


def freeze(workspace: Path, inventory: Path, output: Path, config: dict) -> dict:
    sample, images = read(inventory / "settings.json"), read(inventory / "images.json")
    ids = sample["ids"]
    source = workspace / "data/swebench-lite/public/test.jsonl"
    if (sample["split"] != "test" or len(ids) != len(set(ids)) or len(ids) != 100
            or set(ids) != images.keys() or sha(source.read_bytes()) != sample["public_dataset_sha256"]):
        raise ValueError("Mismatch in frozen public sample")
    tasks = {row["instance_id"]: row for row in map(json.loads, source.read_text(encoding="utf-8-sig").splitlines())
             if row["instance_id"] in images}
    names = [get_swebench_docker_image_name(tasks[k]) for k in ids]
    actual = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", *names],
                                     text=True, timeout=90).splitlines()
    for k, name, digest in zip(ids, names, actual, strict=True):
        task = tasks[k]
        if (not set(task) <= {"instance_id", "repo", "base_commit", "problem_statement"}
                or not re.fullmatch("[a-f0-9]{40}", task["base_commit"])
                or images[k]["name"] != name or images[k]["digest"] != digest
                or task["base_commit"] != images[k]["verified_commit"]):
            raise ValueError(f"Unexpected task or image: {k}")
    inputs = [Path(__file__).resolve(), BASE_CONFIG, *(SOURCE / p for p in (
        "agents/default.py", "run/benchmarks/swebench.py", "environments/docker.py", "models/litellm_model.py",
        "enhanced/adapters.py", "enhanced/contracts.py", "enhanced/events.py", "enhanced/orchestrator.py",
        "enhanced/testing/public_checkout.sh"))]
    for package in ("patch", "diagnosis", "versioning"):
        inputs.extend(sorted((SOURCE / "enhanced" / package).glob("*.py")))
    manifest = {
        "tasks": ids, "split": "test", "modes": ["mini-c"], "final_only": True,
        "model": MODEL, "sample_seed": sample["seed"], "prior_count": sample["prior_count"],
        "max_model_calls": config["agent"]["step_limit"], "cost_limit_usd": config["agent"]["cost_limit"],
        "max_output_tokens": config["model"]["model_kwargs"]["max_completion_tokens"],
        "agent": "DefaultAgent + MemberCAgent", "member_a": False, "member_b": False,
        "testing": "Model-selected checks with optional replay by C. Grade after freezing predictions.",
        "generation": "Native bash edits and submission, C plans, validation, snapshots, rollback and diagnosis.",
        "images": {k: {"name": images[k]["name"], "digest": images[k]["digest"]} for k in ids},
        "revisions": {k: tasks[k]["base_commit"] for k in ids},
        "issue_hashes": {k: sha(tasks[k]["problem_statement"].encode()) for k in ids},
        "source_sha256": {p.relative_to(PROJECT).as_posix(): sha(p.read_bytes()) for p in inputs},
        "public_dataset_sha256": sample["public_dataset_sha256"], "config": config,
    }
    path = output / "manifest.json"
    if path.exists() and read(path) != manifest:
        raise ValueError("Changed frozen inputs. Use a separate output directory.")
    for p in inputs:
        dest = output / "frozen-source" / p.relative_to(PROJECT)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            dest.write_bytes(p.read_bytes())
        if dest.read_bytes() != p.read_bytes():
            raise ValueError(f"Source archive differs for {p.name}")
    save(path, manifest)
    return {k: tasks[k] for k in ids}


@contextmanager
def managed(env: DockerEnvironment):
    try:
        yield env
    finally:
        container, env.container_id = env.container_id, None
        subprocess.run([env.config.executable, "rm", "-f", container], check=True, capture_output=True, timeout=60)


@contextmanager
def session(task: dict, dest: Path, config: dict, model, *, agent_factory=MemberCAgent):
    base = task["base_commit"]
    if not re.fullmatch("[a-f0-9]{40}", base):
        raise ValueError("Expected a full base revision")
    with managed(get_sb_environment(config, task)) as env, managed(DockerEnvironment(
        image=env.config.image, cwd="/testbed", interpreter=["bash", "-c"], timeout=120,
        run_args=env.config.run_args, env={"PATH": "/opt/miniconda3/bin:/usr/local/bin:/usr/bin:/bin"},
    )) as vault:
        result = vault.execute({"command": f"git -c core.hooksPath=/dev/null checkout -q --detach --force {base}"})
        if result["returncode"]:
            raise RuntimeError("Failed to pin the validation checkout")
        versions = VersionManager("/testbed", events=EventLog(dest / "trace"), env=vault)
        if versions.base_revision != base:
            raise ValueError("Incorrect source revision")

        def check_original(command: str) -> dict:
            # A check first written after editing needs the same public checkout and installed package paths.
            try:
                with managed(get_sb_environment(config, task)) as original:
                    result = original.execute({"command": command}, timeout=min(30, original.config.timeout))
                    if original.execute({"command": f"git diff --quiet {base} --"})["returncode"]:
                        return {"returncode": -1, "output": "", "exception_info": "Check changed original tracked files"}
                    return result
            except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
                return {"returncode": -1, "output": "", "exception_info": f"Original checkout unavailable: {type(exc).__name__}"}

        yield agent_factory(model, env, versions=versions, baseline_check=check_original, **config["agent"])


def trial(task: dict, output: Path, config: dict, *, model=None) -> dict:
    key = task["instance_id"]
    dest = output / "cases" / key
    if (dest / "result.json").exists():
        return read(dest / "result.json")
    if (dest / "started.json").exists():
        raise RuntimeError("Review an interrupted run before making new calls")
    start = time.monotonic()
    if model is None:
        model = get_model(config=config["model"])
    with session(task, dest, config, model) as agent:
        verify_isolation()
        save(dest / "started.json", {"time": time.time(), "revision": task["base_commit"]})
        agent.config.output_path = dest / "trajectory.json"
        info = agent.run(task["problem_statement"])
        verify_isolation()
        patch = info.get("submission") or ""
        if patch and info["exit_status"] != "Submitted":
            raise ValueError("Expected a submitted patch")
        usage = [(m.get("extra", {}).get("response") or {}).get("usage") or {} for m in agent.messages]
        row = {
            "instance_id": key, "base_commit": task["base_commit"], "exit_status": info["exit_status"],
            "calls": agent.n_calls, "tools": agent.tools, "cost_usd": agent.cost,
            "input_tokens": sum(u.get("prompt_tokens", 0) for u in usage),
            "output_tokens": sum(u.get("completion_tokens", 0) for u in usage),
            "seconds": round(time.monotonic() - start, 3), "snapshots": len(agent.history),
            "plans": sum(c.plan is not None for c in agent.history), "diagnoses": agent.diagnoses,
            "rejected": agent.rejected, "patch_sha256": sha(patch.encode()), "nonempty": bool(patch.strip()),
        }
        (dest / "prediction.patch").write_bytes(patch.encode())
        save(dest / "result.json", row)
        return row


def main(workspace: Path, inventory: Path, output: Path, workers: int = 5, prepare_only: bool = False, seed: int = 7):
    logging.getLogger("minisweagent.environment").setLevel(logging.WARNING)
    verify_isolation()
    config = configuration(seed=seed)
    tasks = freeze(workspace, inventory, output, config)
    print(f"Frozen {len(tasks)} public tasks and images. A and B disabled.", flush=True)
    if prepare_only:
        return
    key = os.environ.get("OPENAI_API_KEY") or (workspace / "key.txt").read_text(encoding="utf-8-sig").strip()
    if not key or len(key.split()) != 1:
        raise ValueError("Expected the existing OpenAI credential")
    os.environ["OPENAI_API_KEY"] = key
    failures = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = {pool.submit(trial, task, output, config): k for k, task in tasks.items()}
        for i, future in enumerate(as_completed(pending), 1):
            k = pending[future]
            try:
                row = future.result()
            except Exception as error:
                failures[k] = type(error).__name__
                save(output / "errors.json", failures)
                print(i, k, type(error).__name__, flush=True)
                if len(failures) >= 3:
                    for f in pending:
                        f.cancel()
                    raise RuntimeError("Repeated errors; check the run before further model calls") from None
            else:
                print(i, k, row["exit_status"], row["calls"], round(row["cost_usd"], 5), flush=True)
    save(output / "errors.json", failures)
    if failures:
        raise SystemExit(1)
    predictions = []
    for k, task in tasks.items():
        dest = output / "cases" / k
        row, patch = read(dest / "result.json"), (dest / "prediction.patch").read_bytes()
        if (row["instance_id"] != k or row["base_commit"] != task["base_commit"]
                or sha(patch) != row["patch_sha256"] or row["calls"] > config["agent"]["step_limit"]):
            raise ValueError(f"Inconsistent result {k}")
        predictions.append({"instance_id": k, "model_name_or_path": "mini-c-final", "model_patch": patch.decode()})
    save(output / "mini-c-final.json", predictions)


if __name__ == "__main__":
    typer.run(main)
