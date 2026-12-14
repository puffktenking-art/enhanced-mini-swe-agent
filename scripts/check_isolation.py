"""Offline smoke test on locally cached images, with no agent or model credentials."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from a7lite.isolation import DEFAULT_DATA, GIT_MOUNT, bootstrap
from a7lite.verification import docker_run
from a7lite.workspace import load_task


def check_mini(task, files):
    from run_mini_dev import WslDockerEnvironment, DockerEnvironment, builtin_config_dir, get_config_from_spec
    specs = get_config_from_spec(str(builtin_config_dir / "benchmarks/swebench.yaml"))
    cls = WslDockerEnvironment if os.name == "nt" else DockerEnvironment
    args = ["--rm", "--network=none", "--memory=3g", "--cpus=2", "--pids-limit=256", *GIT_MOUNT]
    if os.name != "nt":
        args.insert(0, "--pull=never")
    env = cls(image=task["image"], cwd="/testbed", env=specs["environment"]["env"], timeout=60, run_args=args)
    try:
        init = env.execute({"command": bootstrap(task)})
        if init["returncode"] or "A7_TREE_ISOLATED" not in init["output"]:
            raise RuntimeError(init["output"][-400:])
        source = next(p for p in files if p.endswith(".py"))
        # Modify only the disposable container, never a host checkout.
        test = env.execute({"command": f"""set -e
test "$(git rev-list --all --count)" = 1
if git cat-file -e '{task["base_commit"]}^{{commit}}' 2>/dev/null; then exit 94; fi
if git cat-file -e 'a03c07d835d138086160fa2452b7b7297f41ed9b^{{commit}}' 2>/dev/null; then exit 95; fi
printf '\\n# isolation check\\n' >> './{source}'
git diff HEAD -- './{source}' | grep -F '+# isolation check'
"""})
        if test["returncode"] or "+# isolation check" not in test["output"]:
            raise RuntimeError(test["output"][-400:])
    finally:
        env.cleanup()

PROBE = """
import subprocess
def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()
assert git("rev-list", "--all", "--count") == "1"
assert not git("remote")
assert not git("diff", "HEAD")
assert git("rev-parse", "HEAD^{tree}") == "TREE"
assert subprocess.run(["git","cat-file","-e","BASE^{commit}"],capture_output=True).returncode != 0
print("Isolated",git("rev-parse","HEAD"))
"""

if __name__ == "__main__":
    ids = sys.argv[1:] or [
        "pydicom__pydicom-1139", "pydicom__pydicom-1256", "marshmallow-code__marshmallow-1343",
        "pylint-dev__astroid-1333", "pylint-dev__astroid-1978",
    ]
    for name in ids:
        task, files = load_task(DEFAULT_DATA, name)
        check_mini(task, files)
        body = PROBE.replace("TREE", task["tree"]).replace("BASE", task["base_commit"])
        result = docker_run(task, "", "probe", body)
        if result["status"] != "pass":
            raise RuntimeError(f"{name}: {result}")
        print(name, "mini diff OK, A7-Lite", result["output"].strip(), flush=True)
