"""Generic dev-only inputs and isolated clean checkouts. No per-issue routing."""

import hashlib
import json
import logging
import re
import shlex
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from experiments.v9.drafts import DEV_SHA256, ROOT
from minisweagent.environments.docker import DockerEnvironment

OUT = ROOT / "runs/v9"
DRAFTS = OUT / "original-drafts"
DRAFT_ID = "033fc83277ed8b298cf582db5c0d25d5d47b2e0e3aab958314fe34d01cf7d840"


def sha(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def load(path: Path):
    return json.loads(path.read_bytes())


def write(path: Path, payload: dict):
    with path.open("xb") as stream:
        stream.write((json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode())


def directory(name: str) -> Path:
    if not re.fullmatch("[a-z][a-z0-9-]{1,52}", name):
        raise ValueError("Expected a new local run ID")
    return OUT / name


def dataset():
    data = (ROOT / "dev-public.json").read_bytes()
    if sha(data) != DEV_SHA256:
        raise ValueError("Public dev projection changed")
    rows = {r["instance_id"]: r for r in json.loads(data)}
    payload = (DRAFTS / "predictions.jsonl").read_bytes()
    if sha(payload) != DRAFT_ID or len(rows) != 23:
        raise ValueError("Incorrect first submissions")
    for line in payload.splitlines():
        record = json.loads(line)
        case = record["instance_id"]
        patch = record["model_patch"].encode()
        if patch != (DRAFTS / case / "candidate.patch").read_bytes():
            raise ValueError("Unverified prior draft")
        rows[case]["draft"] = patch
    if any("draft" not in r for r in rows.values()):
        raise ValueError("Incomplete first submissions")
    return rows


def image_id(case: str) -> str:
    tag = f"a7devfix/sweb.eval.x86_64.{case.replace('__', '_1776_')}:v1-20261212"
    return subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}}", tag], text=True, timeout=20
    ).strip()


def command(env, args, *, data=None, timeout=30):
    return subprocess.run(
        ["docker", "exec", "-i", "-w", "/testbed", env.container_id, *args],
        input=data,
        capture_output=True,
        timeout=timeout,
        check=True,
    ).stdout


def package(path: str) -> str:
    if not re.fullmatch(r"(?:[a-zA-Z_]\w*/)+\w+\.py", path):
        raise ValueError("Expected package Python source")
    parts = path.split("/")
    if any(
        p.lower() in ("tests", "test", "docs", "examples", "vendor", "testing") or p.startswith("test_") for p in parts
    ) or parts[-1].endswith(("_test.py", "conftest.py")):
        raise ValueError("Disallowed source path")
    return parts[1] if len(parts) > 2 and parts[0] == "src" else parts[0]


def identifiers(repo: str) -> set[str]:
    return {s.lower() for key in repo.split("/") for s in (key, key.split("-")[0]) if s.isidentifier()}


@contextmanager
def checkout(row: dict, image: str, patch: bytes = b""):
    commit = row["base_commit"]
    if not re.fullmatch(r"[a-f0-9]{40}", commit) or not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
        raise ValueError("Invalid revision or image")
    env = DockerEnvironment(
        image=image,
        cwd="/testbed",
        interpreter=["bash", "-c"],
        forward_env=[],
        env={
            "PATH": "/opt/miniconda3/envs/testbed/bin:/usr/local/bin:/usr/bin:/bin",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PAGER": "cat",
        },
        run_args=[
            "--rm",
            "--pull=never",
            "--network=none",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--memory=3g",
            "--cpus=2",
            "--pids-limit=256",
        ],
    )
    try:
        command(env, ["git", "checkout", "--quiet", "--detach", commit])
        if command(env, ["git", "rev-parse", "HEAD"]).decode().strip() != commit or command(
            env, ["git", "status", "--porcelain"]
        ):
            raise ValueError("Unclean checkout or wrong commit")
        if patch:
            command(env, ["git", "apply", "--index", "-"], data=patch)
            changed = command(env, ["git", "diff", "--cached", "--no-renames", "--raw", "--no-abbrev"]).decode()
            for line in changed.splitlines() or [""]:
                item = re.fullmatch(r":(100644|100755) \1 [0-9a-f]+ [0-9a-f]+ M\t(.+)", line)
                if not item or package(item[2]) not in identifiers(row["repo"]):
                    raise ValueError("Only modifications to existing product files are permitted")
                result = env.execute({"command": "python -m py_compile " + shlex.quote(item[2])}, timeout=12)
                if result["returncode"] != 0:
                    raise SyntaxError("Patched module does not compile under the development interpreter")
            command(env, ["git", "restore", "--staged", "--", "."])
        yield env
    finally:
        subprocess.run(["docker", "rm", "-f", env.container_id], capture_output=True, timeout=30, check=True)
        env.container_id = None


def batch(rows: dict, name: str, execute, workers: int = 3):
    logging.disable(logging.CRITICAL)
    root = directory(name)
    root.mkdir(exist_ok=False, parents=True)

    def run(case):
        out = root / case
        out.mkdir()
        try:
            result = execute(rows[case], out)
            write(out / "result.json", result)
            print(name, case, result.get("status"), flush=True)
            return True
        except Exception as exc:
            write(out / "error.json", {"type": type(exc).__name__})
            print(name, case, type(exc).__name__, flush=True)
            return False

    with ThreadPoolExecutor(max_workers=workers) as pool:
        if not all(list(pool.map(run, rows))):
            raise RuntimeError("Inspect incomplete cases before continuing")
