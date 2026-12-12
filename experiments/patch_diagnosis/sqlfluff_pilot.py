"""One real SWE-bench Lite dev issue. Generation only reads the public issue, source and visible reproduction."""

import ast
import hashlib
import json
import os
import shlex
import subprocess
import time
import urllib.request
from dataclasses import asdict
from pathlib import Path

import typer

from minisweagent.enhanced.adapters import Budget
from minisweagent.enhanced.contracts import IssueContext, PatchCandidate, RepoContext, Snippet, TestResult
from minisweagent.enhanced.events import EventLog
from minisweagent.enhanced.patch.generator import PatchService
from minisweagent.enhanced.patch.validator import PatchPolicy
from minisweagent.enhanced.versioning.manager import VersionManager
from minisweagent.environments.docker import DockerEnvironment
from minisweagent.exceptions import FormatError
from run import HERE, IMAGE, MODEL, MODES, local_model, save

INSTANCE = "sqlfluff__sqlfluff-1625"
FILE = "src/sqlfluff/rules/L031.py"
REPRO = """
import json
from sqlfluff.core import Linter
lint = Linter(dialect="tsql", rules=["L031"])
results = {}
for name, query in [("no_alias","SELECT [hello]\\nFROM\\n    mytable\\n"),
                    ("alias","SELECT a.[hello]\\nFROM\\n    mytable AS a\\n")]:
    node = "test_issue.py::test_" + name
    violations = [(v.rule_code(), v.desc()) for v in lint.lint_string(query).violations]
    results[node] = "FAILED" if violations else "PASSED"
    if violations:
        print("FAILED " + node + " - AssertionError: expected no lint violations, got " + repr(violations))
print("A7_RESULT " + json.dumps(results))
raise SystemExit(int("FAILED" in results.values()))
"""


def check(env, manager, revision, before=None):
    start = time.monotonic()
    command = "PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src /opt/miniconda3/envs/testbed/bin/python -c " + shlex.quote(REPRO)
    output = env.execute({"command": command}, cwd=manager.cwd)
    log, sep, statuses = output["output"].rpartition("A7_RESULT ")
    if not sep or output["returncode"] not in (0, 1):
        raise RuntimeError(output["output"] + output.get("exception_info", ""))
    return TestResult(revision, json.loads(statuses), before or {}, log, time.monotonic() - start,
                      returncode=output["returncode"])


def repository_context(manager, revision):
    code = manager.read(revision, FILE)
    lines = code.splitlines(keepends=True)
    nodes = [n for n in ast.walk(ast.parse(code)) if isinstance(n, ast.FunctionDef)]
    return RepoContext(revision, [Snippet(FILE, f"Rule_L031.{n.name}", n.lineno, n.end_lineno,
                                          "".join(lines[n.lineno - 1:n.end_lineno])) for n in nodes])


def main(workspace: Path, output: Path):
    os.environ.setdefault("MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT", "1")
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    public = json.loads((HERE / "sqlfluff_input.json").read_text(encoding="utf-8"))
    traj_path = workspace / "preliminary/sqlfluff/sqlfluff-1625.traj.json"
    if not traj_path.is_file():
        traj_path = workspace / "sqlfluff-1625.traj.json"
    draft_path = workspace / "a7-runs/sqlfluff-pair-01/draft.patch"
    if traj_path.is_file() and draft_path.is_file():
        traj = json.loads(traj_path.read_text(encoding="utf-8-sig"))
        task = next(m["content"] for m in traj["messages"] if m["role"] == "user")
        issue = IssueContext(task.split("<pr_description>", 1)[1].split("</pr_description>", 1)[0].strip())
        draft = draft_path.read_text(encoding="utf-8")
    else:
        issue, draft = IssueContext(public["issue"]), public["draft"]
    if issue.raw_issue != public["issue"] or hashlib.sha256(draft.encode()).hexdigest() != public["draft_sha256"]:
        raise ValueError("SQLFluff development inputs differ from the frozen public reproduction")
    output.mkdir(parents=True, exist_ok=True)
    model = local_model()
    image = subprocess.check_output(["docker", "image", "inspect", IMAGE, "--format", "{{.Id}}"], text=True).strip()
    with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=5) as resp:
        model_digest = next(m["digest"] for m in json.load(resp)["models"] if m["name"] == "llama3:8b")
    manifest = {"instance_id": INSTANCE, "split": "dev", "model": MODEL, "model_digest": model_digest,
                "seed": 7, "temperature": 0, "max_calls": 1, "max_output_tokens": 384, "image_digest": image,
                "draft_sha256": public["draft_sha256"], "modes": list(MODES),
                "public_input_sha256": hashlib.sha256((HERE / "sqlfluff_input.json").read_bytes()).hexdigest()}
    if (output / "manifest.json").exists() and json.loads((output / "manifest.json").read_text()) != manifest:
        raise ValueError("Existing pilot has different frozen inputs")
    save(output / "manifest.json", manifest)
    for mode, config in MODES.items():
        dest = output / mode
        if (dest / "prediction.json").exists():
            continue
        events = EventLog(dest / "trace")
        env = DockerEnvironment(image=image, cwd="/testbed", timeout=120,
                                run_args=["--rm", "--network=none", "--cpus=2", "--memory=2g", "--pids-limit=160"])
        try:
            versions = VersionManager("/testbed", env=env, policy=PatchPolicy(allowed=(FILE,)), events=events)
            baseline = check(env, versions, versions.base_revision)
            first = PatchCandidate.create(versions.base_revision, draft, reason="Archived model-generated draft shared by all arms.")
            p1 = versions.apply(first)
            ctx = repository_context(versions, p1.revision)
            visible = check(env, versions, p1.revision, baseline.statuses)
            service = PatchService(versions, model, config)
            feedback = service.observe(visible, ctx, draft, [])
            budget, final, error = Budget(1), p1, ""
            try:
                proposed = service.refine(issue, ctx, first, feedback, budget)
                final = versions.apply(proposed)
            except (ValueError, KeyError, TypeError, FormatError) as exc:
                error = f"{type(exc).__name__}: {exc}"
            after = check(env, versions, final.revision, baseline.statuses)
            prediction = versions.export(versions.base_revision, final.snapshot_id)
            versions.restore(versions.base_revision)
            assert check(env, versions, versions.base_revision).statuses == baseline.statuses
            versions.restore(final.snapshot_id)
            assert versions.export(versions.base_revision, final.snapshot_id) == prediction
            save(dest / "visible.json", {"base": asdict(baseline), "first": asdict(visible), "after": asdict(after),
                                         "error": error, "image": image, "snapshot": asdict(final)})
            (dest / "prediction.patch").write_bytes(prediction.encode())
            save(dest / "prediction.json", [{"instance_id": INSTANCE, "model_name_or_path": "a7-c-" + mode,
                                            "model_patch": prediction}])
            print(mode, after.statuses, error, flush=True)
        finally:
            if env.container_id:
                subprocess.run(["docker", "stop", "-t", "1", env.container_id], check=True, capture_output=True)
                env.container_id = None


if __name__ == "__main__":
    typer.run(main)
