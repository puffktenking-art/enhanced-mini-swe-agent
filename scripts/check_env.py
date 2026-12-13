"""Offline smoke on the selected Dev images. No API key or solution is used."""
from pathlib import Path
import sys
import tomllib
import argparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from a7lite.workspace import load_task
from a7lite.retrieval import Index
from a7lite.verification import docker_run

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--docker", action="store_true")
    args = parser.parse_args()
    for name in tomllib.loads((ROOT / "configs/dev.toml").read_text())["dev"]:
        task, files = load_task(ROOT.parent / "benchmark-dev", name)
        index = Index(files)
        found = index.find(task["problem_statement"], k=3)
        print(name, len(index.entries), [r["symbol"] for r in found], flush=True)
        assert found
        if args.docker:
            package = task["repo"].split("/")[1]
            result = docker_run(task, "", "probe", f"import {package} as pkg\nassert pkg.__file__\nprint(pkg.__file__)")
            print(result, flush=True)
            assert result["status"] == "pass" and "/testbed/" in result["output"]
