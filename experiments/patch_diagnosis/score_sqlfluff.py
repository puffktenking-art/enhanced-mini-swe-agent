"""Grade frozen C predictions in fresh official SWE-bench containers using the cached Lite dev dataset."""

import json
import os
import re
import runpy
import subprocess
import sys
from argparse import ArgumentParser
from pathlib import Path
from types import SimpleNamespace

IMAGE = "swebench/sweb.eval.x86_64.sqlfluff_1776_sqlfluff-1625:latest"
INSTANCE = "sqlfluff__sqlfluff-1625"
MODES = ("full", "no_patch_plan", "raw_log")


def cached_manifest(url, headers):
    # Same local build-manifest adapter as the project's earlier SQLFluff pilot.
    match = re.fullmatch(r"https://raw\.githubusercontent\.com/sqlfluff/sqlfluff/([0-9a-f]{40})/([\w./-]+)", url)
    if not match:
        raise ValueError(f"Unexpected manifest URL: {url}")
    commit, path = match.groups()
    output = subprocess.check_output(["docker", "run", "--rm", "--network=none", "-w", "/testbed", "--entrypoint",
                                      "git", IMAGE, "show", f"{commit}:{path}"], text=True)
    return SimpleNamespace(status_code=200, text=output)


def main(run: Path):
    run = run.resolve()
    predictions = [run / mode / "prediction.json" for mode in MODES]
    if not all(p.is_file() for p in predictions):
        raise ValueError("Freeze all three predictions before opening the official evaluator")
    os.environ.update(HF_DATASETS_OFFLINE="1", HF_HUB_OFFLINE="1")
    from swebench.harness.test_spec import python as python_spec

    python_spec.requests = SimpleNamespace(get=cached_manifest)
    grading = run / "official"
    grading.mkdir(exist_ok=True)
    os.chdir(grading)
    rows = {}
    for mode, prediction in zip(MODES, predictions):
        run_id = f"c-{run.name}-{mode}"
        path = grading / "logs/run_evaluation" / run_id / ("a7-c-" + mode) / INSTANCE / "report.json"
        if not path.is_file():
            sys.argv = ["run_evaluation", "--dataset_name", "princeton-nlp/SWE-bench_Lite", "--split", "dev",
                        "--instance_ids", INSTANCE, "--predictions_path", str(prediction), "--cache_level", "instance",
                        "--max_workers", "1", "--run_id", run_id]
            try:
                runpy.run_module("swebench.harness.run_evaluation", run_name="__main__")
            except SystemExit as exc:
                if exc.code not in (0, None):
                    raise
        rows[mode] = json.loads(path.read_text(encoding="utf-8"))[INSTANCE]
    (grading / "summary.json").write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    main(parser.parse_args().run)
