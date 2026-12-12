"""Windows B+C launcher. Smoke uses fixed actions, Run explicitly enables the model."""

import json
import os
import re
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import typer
from jinja2 import StrictUndefined, Template
from mini_c_only import PROJECT, configuration, read, save

from minisweagent.enhanced.events import EventLog
from minisweagent.enhanced.mini_bc import MemberBCAgent, prepare_b42, render_hints
from minisweagent.enhanced.patch.mini_agent import MemberCAgent
from minisweagent.enhanced.repository.shared_context import local_encoding
from minisweagent.enhanced.repository.v3 import VARIANTS
from minisweagent.enhanced.repository.v4.navigation import LIGHT, PREFIX
from minisweagent.enhanced.versioning.manager import VersionManager
from minisweagent.environments.wsl_docker import WslDockerEnvironment
from minisweagent.models import get_model
from minisweagent.models.test_models import DeterministicModel, make_output
from minisweagent.run.benchmarks.swebench import get_swebench_docker_image_name

ROOT = PROJECT.parent
SMOKE_ID = "marshmallow-code__marshmallow-1359"


@contextmanager
def checkout(task: dict, config: dict, *, vault: bool = False):
    settings = dict(config["environment"])
    settings.pop("environment_class")
    # WslDockerEnvironment already supplies this option.
    settings["run_args"] = [arg for arg in settings["run_args"] if arg != "--pull=never"]
    if vault:
        settings["env"] = {"PATH": "/opt/miniconda3/bin:/usr/local/bin:/usr/bin:/bin"}
    env = WslDockerEnvironment(
        image=get_swebench_docker_image_name(task), executable=r"D:\docker\bin\docker.cmd", **settings
    )
    try:
        startup = Template(config["run"]["env_startup_command"], undefined=StrictUndefined).render(**task)
        result = env.execute({"command": startup})
        if result["returncode"]:
            raise RuntimeError(f"Public checkout failed: {result['output']}")
        yield env
    finally:
        env.cleanup()


def smoke_model() -> DeterministicModel:
    path = "src/marshmallow/__init__.py"
    commands = [
        "C_CHECK\nimport marshmallow\nassert getattr(marshmallow, 'BC_SMOKE', False)",
        f"echo 'BC_SMOKE = False' >> {path}",
        "C_RESTORE 0",
        f"echo 'BC_SMOKE = True' >> {path}",
        f"git diff HEAD -- {path} > patch.txt",
        "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt",
    ]
    return DeterministicModel(outputs=[make_output("", [{"command": c}], cost=0) for c in commands])


def run(stage: str, variant: str, issue: str) -> None:
    run_case(stage, variant, issue)


def run_case(stage: str, variant: str, issue: str, dest: Path | None = None) -> None:
    stage = stage.capitalize()
    variant = {"C-ONLY": "C-only", "V1-FULL": "V1", "V1-LIGHT": LIGHT}.get(variant.upper(), variant.upper())
    if stage not in ("Check", "Smoke", "Run") or variant not in (*VARIANTS, "C-only", LIGHT):
        raise ValueError("Unknown stage or variant")
    if stage == "Smoke" and issue != SMOKE_ID:
        raise ValueError("Smoke uses only the default cached marshmallow-1359 image")
    items = read(ROOT / "bench/scripts/lite-dev-10.json")
    test_manifest = ROOT / "bench/scripts/lite-test-20.json"
    if test_manifest.exists():
        items = items + read(test_manifest)
    item = next((r for r in items if r["instance_id"] == issue), None)
    if not item:
        raise ValueError("Choose an issue from lite-dev-10.json or lite-test-20.json")
    public = read(Path(item["task"]))
    task = {k: public[k] for k in ("instance_id", "repo", "base_commit", "problem_statement")}
    rev = task["base_commit"]
    if issue != task["instance_id"] or not re.fullmatch("[a-f0-9]{40}", rev):
        raise ValueError("Invalid task identity")
    config = configuration()
    dest = dest or ROOT / "bench/runs" / f"bc-{stage}-{variant}-{issue}-{datetime.now():%Y%m%d-%H%M%S-%f}"
    dest.mkdir(parents=True, exist_ok=False)
    mode = "C-only" if variant == "C-only" else f"{variant} + C"
    print(f"{stage} {mode}  {issue}\n{dest}")
    retrieval = None
    prompt = ""
    if variant != "C-only":
        retrieval = prepare_b42(Path(item["repo"]), rev, task["problem_statement"], variant)
        save(dest / "retrieval.json", retrieval)
        prompt = PREFIX + render_hints(retrieval)
        (dest / "hints.txt").write_bytes(prompt.encode("utf-8"))
        for rank, hit in enumerate(retrieval["context"]["hits"], 1):
            print(f"  #{rank} {hit['path']}:{hit['start_line']} {hit['symbol']}")
    encoding = local_encoding() if prompt else None
    hint_tokens = len(encoding.encode_ordinary(prompt)) if encoding else (None if prompt else 0)
    print(f"B4.2 initial hint tokens: {hint_tokens}")
    save(
        dest / "settings.json",
        {
            "stage": stage,
            "variant": variant,
            "hint_tokens": hint_tokens,
            "instance_id": issue,
            "base_commit": rev,
            "image": get_swebench_docker_image_name(task),
            "c_update": "15ce5f5",
            "model": config["model"]["model_name"] if stage == "Run" else None,
            "steps": config["agent"]["step_limit"],
            "cost_limit": config["agent"]["cost_limit"],
            "a": False,
            "b46": False,
        },
    )
    if stage == "Check":
        print("Input check complete. No Docker or model calls.")
        return
    if stage == "Run" and not os.getenv("OPENAI_API_KEY"):
        raise ValueError("OPENAI_API_KEY not configured in the nlp environment")
    model = smoke_model() if stage == "Smoke" else get_model(config=config["model"])
    events = EventLog(dest / "trace")

    def original_check(command: str) -> dict:
        with checkout(task, config) as original:
            result = original.execute({"command": command}, timeout=30)
            if original.execute({"command": f"git diff --quiet {rev} --"})["returncode"]:
                return {"returncode": -1, "output": "", "exception_info": "Check changed original tracked files"}
            return result

    with checkout(task, config) as env, checkout(task, config, vault=True) as vault:
        versions = VersionManager("/testbed", events=events, env=vault)
        if versions.base_revision != rev:
            raise ValueError("C validator checkout revision mismatch")
        args = dict(
            config["agent"], output_path=dest / "trajectory.json", versions=versions, baseline_check=original_check
        )
        agent = (
            MemberBCAgent(model, env, retrieval=retrieval, **args)
            if retrieval is not None
            else MemberCAgent(model, env, **args)
        )
        info = agent.run(task["problem_statement"])
    patch = info.get("submission") or ""
    usage = [(m.get("extra", {}).get("response") or {}).get("usage") or {} for m in agent.messages]
    injections = [m for m in agent.messages if m.get("extra", {}).get("source") == "b42_initial_retrieval"]
    matching = [m["content"] for m in injections] == ([prompt] if retrieval else [])
    result = {
        "hint_tokens": hint_tokens,
        "hint_verified": matching,
        "input_tokens": sum(u.get("prompt_tokens", 0) for u in usage) if any(usage) else None,
        "output_tokens": sum(u.get("completion_tokens", 0) for u in usage) if any(usage) else None,
        "exit_status": info["exit_status"],
        "nonempty": bool(patch.strip()),
        "calls": agent.n_calls,
        "cost_usd": agent.cost,
        "snapshots": len(agent.history),
        "diagnoses": agent.diagnoses,
        "b42_injected": getattr(agent, "injected", False),
        "stage": stage,
    }
    if stage == "Smoke":
        trace = [json.loads(line) for line in (dest / "trace/events.jsonl").read_text(encoding="utf-8").splitlines()]
        checks = [(e["phase"], e["snapshot"], e["status"]) for e in trace if e["event"] == "visible_check"]
        expected_checks = [
            ("register", 0, "FAILED"),
            ("after_edit", 1, "FAILED"),
            ("after_edit", 0, "FAILED"),  # Restore replays the registered check on the base.
            ("after_edit", 2, "PASSED"),
        ]
        restores = [e for e in trace if e["event"] == "restore"]
        if (
            info["exit_status"] != "Submitted"
            or "+BC_SMOKE = True" not in patch
            or "+BC_SMOKE = False" in patch
            or checks != expected_checks
            or len({e["check"] for e in trace if e["event"] == "visible_check"}) != 1
            or len(restores) != 1
            or not restores[0]["verified"]
            or restores[0]["snapshot"]["revision"] != rev
            or not any(e["event"] == "agent_restore" and e["number"] == 0 for e in trace)
            or not matching
        ):
            raise RuntimeError(f"Smoke verification failed. Review {dest}; checks={checks}")
        result.update(smoke_verified=True, checks=checks, restore_verified=True)
        save(dest / "result.json", result)
        print(result)
        print("Smoke OK: fixed commands, rollback and submission. No SWE-bench prediction.")
        return
    (dest / "prediction.patch").write_bytes(patch.encode())
    row = {"instance_id": issue, "model_name_or_path": f"mini-bc-{variant}", "model_patch": patch}
    (dest / "predictions.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    save(dest / "result.json", result)
    print(result)


if __name__ == "__main__":
    typer.run(run)
