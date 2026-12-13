"""Validate the requested submission while the agent can still correct a rejected draft."""

import json
import re
import shlex
import sys

from minisweagent import Environment
from minisweagent.enhanced.v101 import admit
from minisweagent.environments.docker import DockerEnvironment
from minisweagent.environments.local import LocalEnvironment

_REJECTED = ("rejected", "")

# Transport a complete UTF-8 diff without the environment normalizing CRLF or merging Git diagnostics.
_SNAPSHOT = r"""
import json, os, subprocess, sys

os.environ["GIT_OPTIONAL_LOCKS"] = "0"
os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"

def git(*args):
    return subprocess.run(
        ["git", "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false"] + list(args),
        check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    ).stdout

head = sys.argv[1]
if git("rev-parse", "--show-prefix").strip() or git("rev-parse", "--verify", "HEAD^{commit}").strip() != head.encode():
    sys.exit(1)
patch = b""
if sys.argv[2] == "capture":
    patch = git("diff", "--no-renames", "--no-ext-diff", "--no-textconv", "--no-color", "--ignore-submodules=none",
                "--src-prefix=a/", "--dst-prefix=b/", head, "--")
print(json.dumps(patch.decode("utf-8")))
"""


def preflight(env: Environment, *, expected_head: str, explicit: str | None = None) -> tuple[str, str]:
    """Submit the exact explicit text, or capture tracked edits only when no text was supplied."""
    if not isinstance(expected_head, str) or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", expected_head):
        return _REJECTED
    if explicit is not None and not isinstance(explicit, str):
        return _REJECTED
    if not explicit:
        local = isinstance(env, LocalEnvironment)
        if not local and not (isinstance(env, DockerEnvironment) and env.container_id):
            return _REJECTED
        mode = "capture" if explicit is None else "empty"
        argv = [sys.executable if local else "python", "-I", "-B", "-S", "-c", _SNAPSHOT, expected_head, mode]
        result = env.execute({"command": argv if local else shlex.join(argv)}, timeout=15)
        if result.get("returncode") != 0 or not re.fullmatch(r'"[^\r\n]*"\s*', result["output"]):
            return _REJECTED
        explicit = json.loads(result["output"])
        if not explicit:
            return "empty", ""
    return admit(env, explicit, origin="explicit", expected_head=expected_head)
