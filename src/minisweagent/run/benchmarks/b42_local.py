"""Development rehearsal: original mini or mini+B4.2 in a private local checkout."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import typer

from minisweagent.agents.default import DefaultAgent
from minisweagent.config import builtin_config_dir, get_config_from_spec
from minisweagent.enhanced.retrieval_agent import RetrievalAgent
from minisweagent.enhanced.repair_agent import RepairAgent
from minisweagent.environments.local import LocalEnvironment
from minisweagent.environments.wsl_docker import WslDockerEnvironment
from minisweagent.models.litellm_model import LitellmModel

app = typer.Typer(add_completion=False)


@app.command()
def main(task: Path, repository: Path, output: Path, with_retrieval: bool = False,
         model: str = "openai/gpt-4.1-mini-2025-04-14", steps: int = 12, cost_limit: float = 0.15,
         docker_image: str = "", retrieval_variant: str = "issue_graph", full_context: bool = False,
         wall_time_limit: int = 600, plan_only: bool = False, with_repair_controller: bool = False,
         deduplicate_context: bool = False, c_context: bool = False):
    """Uses issue/base_commit only; never reads labels or reference patches."""
    if retrieval_variant not in {"bm25", "bm25_graph", "issue_graph", "issue_graph_embedding", "issue_graph_v2"}:
        raise typer.BadParameter("Unknown retrieval variant")
    if with_repair_controller and (not with_retrieval or retrieval_variant != "issue_graph"):
        raise typer.BadParameter("B4.6 requires --with-retrieval --retrieval-variant issue_graph (V1)")
    if deduplicate_context and (not with_retrieval or not full_context):
        raise typer.BadParameter("Context deduplication requires --with-retrieval --full-context")
    if c_context and (not with_retrieval or not full_context or retrieval_variant != "issue_graph" or deduplicate_context):
        raise typer.BadParameter("C context requires V1 issue_graph and full-context; do not combine with deduplicate-context")
    embed = None
    if with_retrieval and retrieval_variant == "issue_graph_embedding" and not plan_only:
        from minisweagent.enhanced.embedding_pilot import BudgetedEmbedder

        os.environ["TIKTOKEN_CACHE_DIR"] = "D:/projects/nlp/cache/tiktoken"
        embed = BudgetedEmbedder(Path("D:/projects/nlp/cache/b42-embeddings"), max_cost=0.01)
    data = json.loads(task.read_text(encoding="utf-8-sig"))
    output = output.resolve()
    checkout = output / "repo"
    revision = subprocess.check_output(["git", "-C", str(repository), "rev-parse", "HEAD"], text=True).strip()
    if revision != data["base_commit"]:
        raise ValueError("Development checkout differs from task base_commit")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Expected a full git commit hash")
    specs = get_config_from_spec(str(builtin_config_dir / "benchmarks/swebench.yaml"))
    config = specs["agent"]
    if not docker_image:
        config["instance_template"] = config["instance_template"].replace("/testbed", checkout.as_posix())
    config.update(step_limit=steps, cost_limit=cost_limit, wall_time_limit_seconds=wall_time_limit,
                  output_path=output / "trajectory.json")
    agent_type = RepairAgent if with_repair_controller else RetrievalAgent if with_retrieval else DefaultAgent
    extra = {"repository_root": str(checkout), "base_commit": revision,
             "retrieval_variant": retrieval_variant,
             "full_context": full_context,
             "embed": embed} if with_retrieval else {}
    if deduplicate_context:
        extra["deduplicate_context"] = True
    if c_context:
        extra["c_context"] = True
    model_config = dict(specs["model"])
    model_config.pop("model_class", None)
    model_config["model_name"] = model
    model_config["model_kwargs"] = model_config.get("model_kwargs", {}) | {
        "temperature": 0, "timeout": 90, "num_retries": 2,
    }
    if plan_only:
        typer.echo(json.dumps({"instance_id": data["instance_id"], "agent": agent_type.__name__,
                              "agent_config": config, "model_config": model_config,
                              "image": docker_image, "retrieval": extra}, default=str))
        return
    output.mkdir(parents=True, exist_ok=False)
    shutil.copytree(repository, checkout, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    environment = (
        WslDockerEnvironment(image=docker_image, cwd="/testbed", env=specs["environment"]["env"], timeout=45)
        if docker_image else LocalEnvironment(cwd=str(checkout), timeout=45)
    )
    try:
        if docker_image:
            reset = environment.execute({"command": f"git reset --hard {revision}"})
            if reset["returncode"]:
                raise ValueError("Task base_commit is unavailable in this disposable container")
        actual = environment.execute({"command": "git rev-parse HEAD && git status --porcelain"})
        if actual["returncode"] or actual["output"].strip() != revision:
            raise ValueError("Execution checkout must be clean and match the task base_commit")
        agent = agent_type(
            LitellmModel(**model_config),
            environment, **config, **extra,
        )
        result = agent.run(data["problem_statement"])
        captured = environment.execute({"command": "git diff"})
        capture_path = "working-tree.diff" if captured["returncode"] == 0 else "diff-capture-error.txt"
        (output / capture_path).write_text(captured["output"], encoding="utf-8")
    finally:
        if docker_image:
            environment.cleanup()
    (output / "predictions.jsonl").write_text(json.dumps({
        "instance_id": data["instance_id"], "model_name_or_path": "mini-b42" if with_retrieval else "mini",
        "model_patch": result.get("submission", ""),
    }) + "\n", encoding="utf-8")
    typer.echo(json.dumps({"exit_status": result.get("exit_status"), "calls": agent.n_calls,
                           "cost": agent.cost, "output": str(output)}))


if __name__ == "__main__":
    app()
