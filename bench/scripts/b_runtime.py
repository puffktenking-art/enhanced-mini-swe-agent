"""Shared, network-isolated SWE-bench workspaces for generation and visible checks."""

import os
import re
import subprocess
from contextlib import contextmanager
from pathlib import Path

from b_httpbin import fingerprint, local_httpbin

from minisweagent.environments.docker import DockerEnvironment

RUN_ARGS = [
    "--rm",
    "--pull=never",
    "--network=none",
    "--cap-drop=ALL",
    "--security-opt=no-new-privileges",
    "--memory=3g",
    "--cpus=2",
    "--pids-limit=256",
]
ENV = {
    "BASH_ENV": "/root/.bashrc",
    "PAGER": "cat",
    "MANPAGER": "cat",
    "LESS": "-R",
    "PIP_PROGRESS_BAR": "off",
    "TQDM_DISABLE": "1",
    "PYTHONDONTWRITEBYTECODE": "1",
}
# Export only the specified commit, preserving the image's installed dependencies and ignored build products.
CHECKOUT = r"""
set -eu -o pipefail
test "$PWD" = /testbed
git -c core.hooksPath=/dev/null checkout -q --detach --force "$base"
git clean -qfd
python - "$base" <<'PUBLIC_TREE'
import shutil, subprocess, tempfile, sys
from pathlib import Path
base = sys.argv[1]
with tempfile.TemporaryDirectory() as tmp:
    repo = Path(tmp) / "public"
    subprocess.run(["git","init","-q",str(repo)], check=True)
    subprocess.run(["git","-C",str(repo),"fetch","-q","--no-tags","--depth=1","file:///testbed",base],check=True)
    subprocess.run(["git","-C",str(repo),"config","core.filemode","false"],check=True)
    (repo/".git"/"HEAD").write_text(base+"\n")
    subprocess.run(["git","-C",str(repo),"read-tree",base],check=True)
    shutil.move(".git", str(Path(tmp)/"image-history"))
    shutil.move(str(repo/".git"), ".git")
PUBLIC_TREE
test "$(git rev-parse HEAD)" = "$base"
test "$(git rev-list --count HEAD)" = 1
test -z "$(git status --porcelain)"
"""


def image_for(task: dict, *, fixed: bool = True) -> dict:
    instance = task["instance_id"]
    if not re.fullmatch(r"[\w.-]+__[\w.-]+-\d+", instance):
        raise ValueError("Invalid task id")
    image = "sweb.eval.x86_64." + instance.replace("__", "_1776_").lower()
    name = f"a7devfix/{image}:v1-20261212" if fixed else f"swebench/{image}:latest"
    image_id = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", name], text=True).strip()
    if not re.fullmatch("sha256:[a-f0-9]{64}", image_id):
        raise ValueError("Docker image is missing an immutable identity")
    pin = {"name": name, "digest": image_id}
    if not fixed and task.get("repo") == "psf/requests" and (wheels := os.getenv("MSWEA_HTTPBIN_WHEELS")):
        pin["httpbin"] = fingerprint(Path(wheels))
    return pin


@contextmanager
def workspace(task: dict, pin: dict):
    rev = task["base_commit"]
    if not re.fullmatch("[a-f0-9]{40}", rev) or not re.fullmatch("sha256:[a-f0-9]{64}", pin["digest"]):
        raise ValueError("Invalid revision or image")
    env = DockerEnvironment(
        image=pin["digest"],
        cwd="/testbed",
        env=ENV.copy(),
        run_args=RUN_ARGS + (["--add-host=httpbin.org:127.0.0.1"] if pin.get("httpbin") else []),
        interpreter=["bash", "-c"],
        timeout=75,
        container_timeout="40m",
    )
    try:
        result = env.execute({"command": "base=" + rev + "\n" + CHECKOUT}, timeout=120)
        if result["returncode"] != 0:
            raise RuntimeError("Could not isolate the public checkout: " + result["output"][-800:])
        if pin.get("httpbin"):
            wheels = Path(os.environ["MSWEA_HTTPBIN_WHEELS"])
            if fingerprint(wheels) != pin["httpbin"]:
                raise ValueError("Changed loopback fixture")
            local_httpbin(env, wheels)
        yield env
    finally:
        cid, env.container_id = env.container_id, None
        subprocess.run(["docker", "rm", "-f", cid], capture_output=True, timeout=45, check=True)


def pipe(env: DockerEnvironment, args: list[str], data: bytes, *, timeout: int = 90) -> dict:
    cmd = [
        "docker",
        "exec",
        "-i",
        "-w",
        "/testbed",
        "-e",
        "BASH_ENV=/root/.bashrc",
        "-e",
        "PYTHONDONTWRITEBYTECODE=1",
        *(["-e", "HTTPBIN_URL=" + env.config.env["HTTPBIN_URL"]] if "HTTPBIN_URL" in env.config.env else []),
        env.container_id,
        "timeout",
        str(timeout),
        *args,
    ]
    result = subprocess.run(cmd, input=data, capture_output=True, timeout=timeout + 25)
    return {"returncode": result.returncode, "output": (result.stdout + result.stderr).decode("utf-8", "replace")}


def apply_source(env: DockerEnvironment, diff: str) -> tuple[bool, str]:
    if not diff.strip() or len(diff.encode()) > 200000:
        return False, "Missing or oversized candidate"
    output = pipe(env, ["git", "apply", "--index", "-"], diff.encode())
    if output["returncode"]:
        return False, "Could not apply the candidate to the base: " + output["output"][-400:]
    check = env.execute(
        {
            "command": r"""python - <<'VALIDATE'
from pathlib import Path
import subprocess,sys
files = subprocess.check_output(["git","diff","--cached","--name-only","-z"]).decode().rstrip("\0").split("\0")
if not any(files):
    sys.exit("No source change")
for name in files:
    p=Path(name)
    if (p.is_symlink() or {"tests","test",".git"}.intersection(p.parts) or p.name.startswith("test_")
        or p.name.endswith("_test.py")):
        sys.exit("Only submit production code; remove test and helper changes")
    if p.is_file() and p.suffix==".py":
        compile(p.read_bytes(),name,"exec")
VALIDATE"""
        }
    )
    return check["returncode"] == 0, check["output"][-500:]


def public_task(data: Path, key: str) -> dict:
    from b42_sources import read

    task = next(t for t in read(data / "tasks.json") if t["instance_id"] == key)
    return {k: task[k] for k in ("instance_id", "repo", "base_commit", "problem_statement")}
