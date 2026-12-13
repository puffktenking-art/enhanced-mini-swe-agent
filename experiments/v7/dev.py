"""Local, dev-only paired runs. Work on each input once and preserve failed drafts."""

import hashlib
import json
import logging
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import typer
import yaml

from experiments.v7 import astroid_checks, dicom, scientific, sql
from experiments.v7.gate import accept, clean_controls, failures
from experiments.v7.model import BudgetModel
from experiments.v7.pilot import AST, CASES, EXAMPLES, REPO, ROOT, SQL, sandbox, visible
from experiments.v7.revision import revise
from experiments.visible_pair import save
from minisweagent.agents.default import DefaultAgent

RUNS = ROOT / "runs/v7"
PILOTS = {SQL: "pair-06", AST: "pair-03"}
PREFIXES = {
    "sqlfluff": "src/sqlfluff/",
    "pylint-dev": "astroid/",
    "pvlib": "pvlib/",
    "pyvista": "pyvista/",
    "marshmallow-code": "src/marshmallow/",
    "pydicom": "pydicom/",
}
app = typer.Typer()


def dataset() -> dict[str, dict]:
    checks = sql.CHECKS | scientific.CHECKS | dicom.CHECKS | astroid_checks.CHECKS
    public = (ROOT / "dev-public.json").read_bytes()
    if hashlib.sha256(public).hexdigest() != "ab8556ee6cf43dd248b40cfb63f70935f45a26a481ca578e76f685641e262859":
        raise ValueError("Use the verified public Lite dev projection")
    rows = {row["instance_id"]: row for row in json.loads(public)}
    if len(rows) != 23 or rows.keys() != checks.keys() | PILOTS.keys():
        raise ValueError("The reviewed manifest must cover only the 23 dev IDs")
    for case, (args, code) in checks.items():
        CASES[case] = (rows[case]["base_commit"], PREFIXES[case.split("__")[0]], args)
        EXAMPLES[case] = code
    return rows


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def folder(name: str) -> Path:
    if not re.fullmatch(r"dev-[0-9a-z-]+", name):
        raise ValueError("Use a dev-* run name")
    return RUNS / name


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def image_for(case: str) -> str:
    tag = f"a7devfix/sweb.eval.x86_64.{case.replace('__', '_1776_')}:v1-20261212"
    return subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", tag], text=True).strip()


def start_case(case: str, out: Path):
    image = image_for(case)
    save(
        out,
        "manifest.json",
        {
            "instance_id": case,
            "base_commit": CASES[case][0],
            "image": image,
            "tests": CASES[case][2],
            "public_sha256": digest(EXAMPLES[case].encode()),
        },
    )
    if case in PILOTS:
        baseline, selected = RUNS / "pair-02" / case, RUNS / PILOTS[case] / case
        base, draft, revision = (
            load(f / "observed.json") for f in (baseline / "base", baseline / "draft", selected / "revision")
        )
        if image != load(baseline / "manifest.json")["image"] or not accept(base, draft, revision):
            raise ValueError("Unverified pilot evidence")
        for src in (baseline / "base", baseline / "draft", selected / "revision"):
            shutil.copytree(src, out / src.name)
        candidate = (selected / "selected.patch").read_bytes()
        if candidate != (selected / "revision/candidate.patch").read_bytes():
            raise ValueError("Pilot selection changed")
        (out / "selected.patch").write_bytes(candidate)
        save(
            out,
            "result.json",
            {
                "status": "accepted_revision",
                "source": PILOTS[case],
                "failed": failures(base, draft),
                "selected_sha256": digest(candidate),
                "draft_sha256": digest((baseline / "draft/candidate.patch").read_bytes()),
            },
        )
        return
    base = visible(case, image, out, "base")
    if not clean_controls(base):
        raise ValueError("Review the original repository test controls")


def batch(cases: list[str], run: Path, action, workers: int, phase: str):
    logging.disable(logging.CRITICAL)

    def worker(case):
        out = run / case
        began = time.monotonic()
        print(phase, case, "started", flush=True)
        try:
            action(case, out)
        except Exception as exc:
            save(out, phase + "-error.json", {"error_type": type(exc).__name__})
            print(phase, case, "incomplete", type(exc).__name__, flush=True)
            return False
        print(phase, case, "complete", round(time.monotonic() - began, 1), flush=True)
        return True

    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(worker, cases))
    if not all(results):
        raise typer.Exit(1)


@app.command()
def prepare(name: str, workers: int = typer.Option(3, min=1, max=4)):
    rows, run = dataset(), folder(name)
    run.mkdir(parents=True)
    for case in rows:
        (run / case).mkdir()
    batch(list(rows), run, start_case, workers, "prepare")


def draft_case(case: str, out: Path, issue: str):
    manifest = load(out / "manifest.json")
    image = manifest["image"]
    config = yaml.safe_load((REPO / "src/minisweagent/config/benchmarks/swebench.yaml").read_text(encoding="utf-8"))
    start = time.monotonic()
    model = BudgetModel(ROOT, out, start + 300, config["model"])
    model.call_limit = 25
    try:
        with sandbox(case, image) as env:
            agent = DefaultAgent(
                model,
                env,
                **(config["agent"] | {"step_limit": 25, "cost_limit": 0.475, "wall_time_limit_seconds": 300}),
            )
            submission = agent.run(task=issue)
        patch = submission.get("submission", "").encode()
        save(out, "generation.json", {"exit_status": submission.get("exit_status"), "draft_sha256": digest(patch)})
        if not patch.strip():
            save(out, "result.json", {"status": "empty_draft"})
            return
        base = load(out / "base/observed.json")
        initial = visible(case, image, out, "draft", patch)
        failed = failures(base, initial)
        status = "needs_review" if failed else "draft_passed"
        if not failed and (set(base) != set(initial) or set(initial.values()) != {"passed"}):
            status = "inconclusive"
        (out / "selected.patch").write_bytes(patch)
        save(
            out,
            "result.json",
            {"status": status, "failed": failed, "draft_sha256": digest(patch), "selected_sha256": digest(patch)},
        )
        print(case, status, failed[:5], flush=True)
    finally:
        save(out, "usage.json", {"calls": model.calls, "upper_usd": model.spent, "seconds": time.monotonic() - start})


@app.command()
def drafts(name: str, workers: int = typer.Option(3, min=1, max=4)):
    rows, run = dataset(), folder(name)
    for case in rows:
        out = run / case
        base = load(out / "base/observed.json")
        manifest = load(out / "manifest.json")
        if (
            manifest["public_sha256"] != digest(EXAMPLES[case].encode())
            or manifest["tests"] != CASES[case][2]
            or manifest["image"] != image_for(case)
            or not clean_controls(base)
        ):
            raise ValueError(f"Preflight mismatch: {case}")
    (run / "drafts.lock").touch(exist_ok=False)

    def generate(case, out):
        draft_case(case, out, rows[case]["problem_statement"])

    batch([c for c in rows if c not in PILOTS], run, generate, workers, "draft")


@app.command()
def correct(name: str, source: str, review: Path, workers: int = typer.Option(2, min=1, max=3)):
    rows, run, previous = dataset(), folder(name), folder(source)
    diagnoses = load(review)
    if not diagnoses or not diagnoses.keys() <= rows.keys() or any(len(text) < 60 for text in diagnoses.values()):
        raise ValueError("Every requested correction needs a technical failure analysis")
    run.mkdir()
    save(run, "analyses.json", diagnoses)
    for case in diagnoses:
        (run / case).mkdir()

    def repair(case, out):
        old = previous / case
        prior = load(old / "usage.json")
        image = load(old / "manifest.json")["image"]
        model = BudgetModel(ROOT, out, time.monotonic() + max(0, 300 - prior["seconds"]), {})
        model.call_limit = min(1, 30 - prior["calls"])
        try:
            result = revise(case, image, rows[case]["problem_statement"], old, out, model, diagnoses[case])
            save(out, "result.json", result)
            print(case, result, flush=True)
        finally:
            save(out, "usage.json", {"calls": model.calls, "upper_usd": model.spent})

    batch(list(diagnoses), run, repair, workers, "correct")


if __name__ == "__main__":
    app()
