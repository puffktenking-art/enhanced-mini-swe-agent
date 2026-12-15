"""Export missing SWE-bench Lite Dev tasks from local Docker images into benchmark-dev (0 API calls)."""
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from a7lite.workspace import load_task

DEV_JSONL = ROOT.parent / "bench" / "data" / "swe-bench-lite-dev.jsonl"
OUT_DIR = ROOT.parent / "benchmark-dev"


def export_one(row):
    name = row["instance_id"]
    rev = row["base_commit"]
    image = "swebench/sweb.eval.x86_64." + name.lower().replace("__", "_1776_") + ":latest"
    dest = OUT_DIR / name
    if (dest / "task.json").is_file() and (dest / "repo").is_dir():
        load_task(OUT_DIR, name)
        return "cached"

    docker = ["wsl.exe", "-d", "docker-d", "--", "docker"] if os.name == "nt" else ["docker"]
    script = (
        f"set -e\n"
        f"test \"$(git -C /testbed rev-parse '{rev}^{{tree}}')\" = \"$(git -C /testbed rev-parse 'HEAD^{{tree}}')\"\n"
        f"git -C /testbed branch --force __export_base '{rev}' >/dev/null\n"
        f"git clone --quiet --depth 1 --branch __export_base --bare file:///testbed /tmp/bare.git\n"
        f"tar -C /tmp -cf - bare.git\n"
    )
    with tempfile.TemporaryDirectory(dir=ROOT / "tmp") as td:
        tar_path = Path(td) / "bare.tar"
        proc = subprocess.run(
            [*docker, "run", "--pull=never", "--rm", "--network=none", "-i", image, "bash", "-s"],
            input=script.encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=120,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Docker export failed for {name}: {proc.stderr.decode('utf-8', 'replace')}")
        tar_path.write_bytes(proc.stdout)
        with tarfile.open(tar_path, "r:") as tf:
            tf.extractall(td, filter="data")
        stage = Path(td) / "stage"
        stage.mkdir()
        (stage / "task.json").write_text(
            json.dumps(
                {k: row[k] for k in ("instance_id", "repo", "base_commit", "problem_statement")},
                ensure_ascii=False,
                indent=2,
            ) + "\n",
            encoding="utf-8",
        )
        subprocess.run(
            ["git", "clone", "--quiet", "-c", "core.autocrlf=false", str(Path(td) / "bare.git"), str(stage / "repo")],
            check=True,
            timeout=120,
        )
        if dest.exists():
            shutil.rmtree(dest)
        shutil.move(str(stage), str(dest))
    load_task(OUT_DIR, name)
    return "exported"


def main(targets=None):
    rows = [json.loads(line) for line in DEV_JSONL.read_text(encoding="utf-8").splitlines() if line.strip()]
    wanted = set(targets or ())
    for row in rows:
        if wanted and row["instance_id"] not in wanted:
            continue
        status = export_one(row)
        print(f"{row['instance_id']}: {status}", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
