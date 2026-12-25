"""Run the frozen Lite roster from local Docker images. No grading data in agent inputs."""

import hashlib
import json
import logging
import os
import subprocess
from contextlib import ExitStack
from pathlib import Path

import typer

import b_trial as b
import muse_go as go
from b_runtime import image_for, workspace
from test_policy import INSTRUCTION, DirectSubmitAgent

ARMS = ("mini", "B-Trace", "B-Trace-Adaptive", "SWE-agent")
ABLATIONS = ("B-Trace-Adaptive-NoFeedback", "B-Trace-NoFeedback", "mini-Adaptive-NoFeedback")
ROSTER = Path(__file__).with_name("muse_test100.json")


def public_tasks(source: Path | None, selected: list[dict]) -> list[dict]:
    if source:
        rows = [
            json.loads(s)
            for s in source.read_text(encoding="utf-8-sig").splitlines()
            if s.strip()
        ]
    else:
        from datasets import load_dataset

        rows = load_dataset(
            "princeton-nlp/SWE-bench_Lite", split="test"
        ).select_columns(["instance_id", "repo", "base_commit", "problem_statement"])
    lookup = {row["instance_id"]: row for row in rows}
    tasks = []
    for pin in selected:
        task = {
            k: lookup[pin["instance_id"]][k]
            for k in ("instance_id", "repo", "base_commit", "problem_statement")
        }
        digest = hashlib.sha256(task["problem_statement"].encode()).hexdigest()
        if (
            task["base_commit"] != pin["base_commit"]
            or task["repo"] != pin["repo"]
            or digest != pin["issue_sha256"]
        ):
            raise ValueError(f"Task mismatch: {pin['instance_id']}")
        tasks.append(task)
    return tasks


def run_one(task: dict, arm: str, folder: Path, live: bool) -> dict:
    k = task["instance_id"]
    dest = folder / arm / k
    result = dest / "result.json"
    if result.exists():
        return json.loads(result.read_bytes())
    pin = image_for(task, fixed=False)
    if live:
        print("Go usage", go.allowance(), flush=True)
    dest.mkdir(parents=True, exist_ok=True)
    data = folder / "bench" / k
    if arm.startswith("B-"):
        data = folder / "bench" / arm / k
        rev = task["base_commit"]
        archive = data / "archives" / f"{rev}.tar.gz"
        archive.parent.mkdir(parents=True, exist_ok=True)
        with archive.open("wb") as out:
            subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--network=none",
                    "--pull=never",
                    "-w",
                    "/testbed",
                    pin["digest"],
                    "git",
                    "archive",
                    "--format=tar.gz",
                    f"--prefix=repo-{rev}/",
                    rev,
                ],
                stdout=out,
                check=True,
                timeout=120,
            )
        (data / "tasks.json").write_text(
            json.dumps([task | {"sha256": b.sha(archive)}]), encoding="utf8"
        )
    config = b.get_config_from_spec(b.DEFAULT_CONFIG_FILE)
    with ExitStack() as stack:
        env = stack.enter_context(workspace(task, pin))
        client = go.Client(stack.enter_context(go.session()), dest) if live else None
        if arm == "SWE-agent":
            import b_swe

            b_swe.MODEL, b_swe.MAX_OUTPUT = go.MODEL, 8192
            engine = client
        else:
            engine = go.model(client, config["model"]) if live else b.smoke_model()
        if arm == "mini-direct-submit":
            options = config["agent"] | {
                "system_template": config["agent"]["system_template"] + INSTRUCTION,
                "step_limit": b.STEP_LIMIT,
                "wall_time_limit_seconds": b.TIME_LIMIT,
                "cost_limit": b.ARM_LIMIT / b.USD,
                "output_path": dest / "trajectory.json",
            }
            agent = DirectSubmitAgent(engine, env, **options)
        else:
            agent = b.agent_for(stack, env, engine, task, config, data, dest, arm, pin)
        if client:
            import time

            client.deadline = time.monotonic() + b.TIME_LIMIT
        final = agent.run(task["problem_statement"])
        patch = final.get("submission") or ""
        if not live and "b_smoke.py" not in patch:
            raise RuntimeError("Smoke did not submit a patch")
        record = dict(
            instance_id=k,
            model_name_or_path=arm,
            model_patch=patch,
            calls=agent.n_calls,
            exit=final["exit_status"],
            image=pin["digest"],
        )
        tmp = result.with_suffix(".tmp")
        tmp.write_text(json.dumps(record), encoding="utf8")
        tmp.replace(result)
        return record


def main(
    output: Path = typer.Option(..., "--output"),
    arm: str = "mini",
    start: int = typer.Option(1, min=1),
    count: int = typer.Option(1, min=1),
    source: Path | None = None,
    live: bool = False,
    pull: bool = False,
    model: str = "muse-ember-1.1",
    roster: Path = ROSTER,
) -> None:
    pins = json.loads(roster.read_bytes())
    if arm not in (*ARMS, *ABLATIONS, "mini-Adaptive", "mini-direct-submit", "all", "ablations"):
        raise typer.BadParameter("Unknown experiment arm")
    if start + count - 1 > len(pins):
        raise typer.BadParameter(f"Check range within 1..{len(pins)}")
    if roster.resolve() != ROSTER.resolve() and source is None:
        raise typer.BadParameter("A custom roster requires --source with public task fields")
    logging.disable(logging.INFO)
    b.STEP_LIMIT = 250
    arms = ARMS if arm == "all" else ABLATIONS if arm == "ablations" else (arm,)
    folder = output.resolve() / ("live" if live else "smoke")
    folder.mkdir(parents=True, exist_ok=True)
    go.MODEL = model
    go.LAB = folder
    go.SHARED = folder / "quota.stop"
    if live and ((folder / "pause").exists() or go.SHARED.exists()):
        raise typer.BadParameter("Paused. Verify the allowance before resuming.")
    selected = pins[start - 1 : start - 1 + count]
    tasks = public_tasks(source, selected)
    if any(a.startswith("B-") for a in arms):
        import tiktoken

        os.environ.setdefault("TIKTOKEN_CACHE_DIR", str(folder / "tiktoken"))
        tiktoken.get_encoding("o200k_base")
        if b.local_encoding() is None:
            raise RuntimeError("Tokenizer cache unavailable")
    for task in tasks:
        if pull:
            image = (
                "swebench/sweb.eval.x86_64."
                + task["instance_id"].replace("__", "_1776_").lower()
                + ":latest"
            )
            subprocess.run(["docker", "pull", image], check=True)
        for name in arms:
            row = run_one(task, name, folder, live)
            print(name, row["instance_id"], row["exit"], row["calls"], flush=True)
    for name in arms:
        rows = [
            json.loads(p.read_bytes())
            for p in sorted((folder / name).glob("*/result.json"))
        ]
        preds = [
            {k: row[k] for k in ("instance_id", "model_name_or_path", "model_patch")}
            for row in rows
        ]
        (folder / f"{name}.json").write_text(
            json.dumps(preds, indent=2), encoding="utf8"
        )


if __name__ == "__main__":
    typer.run(main)
