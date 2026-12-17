"""Short, local checks inside the isolated benchmark workspace only."""

import re
from hashlib import sha256

from minisweagent.enhanced.repair.adaptive import SNAPSHOT
from minisweagent.environments.docker import DockerEnvironment

CAPTURE = r"""python -I - <<'CHECKPOINT'
from pathlib import Path
import subprocess, sys
def git(*args):
    return subprocess.check_output(['git','diff','--no-ext-diff','--no-textconv',*args,'HEAD','--'])
names = git('--name-only','-z').decode().rstrip('\0').split('\0')
if not 1 <= len(names) <= 12:
    sys.exit(1)
for name in names:
    p = Path(name)
    if (p.suffix != '.py' or not p.is_file() or p.is_symlink() or p.stat().st_size > 2000000
        or {'test','tests','.git'}.intersection(p.parts) or p.name.startswith('test_')
        or p.name.endswith('_test.py') or p.name in {'conftest.py','setup.py'}):
        sys.exit(1)
    compile(p.read_bytes(),name,'exec')
patch = git()
if len(patch) > 200000 or b'GIT binary patch' in patch or b'Binary files ' in patch:
    sys.exit(1)
sys.stdout.buffer.write(patch)
CHECKPOINT"""

RUN = r"""python -I - <<'CHECK_INPUT'
import ast, hashlib, pathlib, sys
p = pathlib.Path('/tmp/issue_check.py')
if p.is_symlink() or not p.is_file() or p.stat().st_size > 8192:
    sys.exit(1)
raw = p.read_bytes()
tree = ast.parse(raw)
if not any(isinstance(node, ast.Assert) for node in ast.walk(tree)):
    sys.exit(1)
print(hashlib.sha256(raw).hexdigest())
CHECK_INPUT"""


def capture(env: DockerEnvironment, revision: str) -> str:
    result = env.execute({"command": CAPTURE}, timeout=6)
    diff = result["output"]
    if result["returncode"] or not diff.startswith("diff --git ") or sha256(diff.encode()).hexdigest() != revision:
        return ""
    return diff


def classify(output: str, code: int) -> str:
    if code == 0:
        return "pass"
    if code != 1 or "Traceback (most recent call last)" not in output:
        return "unknown"
    if re.search(r"^(?:ImportError|ModuleNotFoundError|SyntaxError|NameError|FileNotFoundError)\b", output, re.M):
        return "unknown"
    if re.search(r"^AssertionError\b", output, re.M) or 'File "/testbed/' in output:
        return "fail"
    return "unknown"


def check(env: DockerEnvironment, expected: str, revision: str) -> tuple[str, str, str]:
    if not isinstance(env, DockerEnvironment) or "--network=none" not in env.config.run_args:
        return "unknown", "", "Requires an isolated Docker workspace."
    result = env.execute({"command": RUN}, timeout=3)
    digest = result["output"].strip()
    if result["returncode"] or not re.fullmatch(r"[0-9a-f]{64}", digest):
        return "unknown", "", "Missing or invalid assertion script."
    if expected and digest != expected:
        return "unknown", digest, "Script changed."
    command = "set -o pipefail; PYTHONPATH=/testbed timeout -k 1 10 python /tmp/issue_check.py 2>&1 | tail -c 1600"
    result = env.execute({"command": command}, timeout=13)
    after = env.execute({"command": SNAPSHOT}, timeout=5)
    if after["returncode"] or not after["output"].startswith(revision + " "):
        return "unknown", digest, "Tracked source changed during the check."
    detail = result["output"]
    return classify(detail, result["returncode"]), digest, detail[-500:]
