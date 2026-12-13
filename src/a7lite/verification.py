"""Fresh networkless containers. No host mounts, API credentials or reference patches."""
import ast
import base64
import os
import re
import shlex
import subprocess
import time
import uuid
from .evidence import qualify_check
from .issue.quality import coverage_gap, validate_probe
from .workspace import digest


def command(kind, body):
    if not 0 < len(body) <= 4000:
        raise ValueError("Expected a short check")
    if kind == "probe":
        try:
            tree = ast.parse(body)
        except SyntaxError as exc:
            raise ValueError(f"Probe syntax error on line {exc.lineno}") from None
        if not any(isinstance(n, ast.Assert) for n in tree.body):
            raise ValueError("Include a top-level assert on observable behavior")
        encoded = base64.b64encode(body.encode()).decode()
        return (f"printf %s {encoded} | base64 -d > /tmp/a7_probe.py\n"
                "python -c \"exec(compile(open('/tmp/a7_probe.py').read(), 'probe.py', 'exec'))\"")
    if kind == "pytest" and re.fullmatch(r"[\w./-]+\.py(?:::[\w.]+){0,2}", body) and ".." not in body and not body.startswith("/"):
        return "python -m pytest -q --disable-warnings --tb=short -- " + shlex.quote(body)
    raise ValueError("Use probe or one repository pytest path, optionally with ::Class::test")


def docker_run(task, patch, kind, body, seconds=45):
    docker = ["wsl.exe", "-d", "docker-d", "--", "docker"] if os.name == "nt" else ["docker"]
    name = "a7lite-" + uuid.uuid4().hex
    script = """set -e
export PATH=/opt/miniconda3/envs/testbed/bin:/opt/miniconda3/bin:$PATH
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH=/testbed:/testbed/src
test "$(git rev-parse 'HEAD^{tree}')" = 'TREE_HASH' || { echo 'Tree mismatch'; exit 92; }
git diff --quiet HEAD -- || { echo 'Dirty checkout'; exit 93; }
""".replace("TREE_HASH", task["tree"])
    if patch:
        script += "printf %s " + base64.b64encode(patch.encode()).decode() + " | base64 -d | git apply -\n"
    script += "echo A7_CHECK_BEGIN\n" + command(kind, body) + "\n"
    argv = docker + ["run", "--pull=never", "--rm", "--network=none", "--name", name,
                     "--memory=3g", "--pids-limit=256", "--cpus=2", "-i", "-w", "/testbed",
                     task["image"], "timeout", "-k", "2", str(seconds), "bash", "-s"]
    try:
        p = subprocess.run(argv, input=script.encode(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=seconds + 12)
    except subprocess.TimeoutExpired:
        subprocess.run(docker + ["rm", "-f", name], capture_output=True, timeout=15)
        return {"status": "unknown", "output": "Container timeout"}
    out = p.stdout.decode("utf-8", "replace").replace("\x00", "")
    if "A7_CHECK_BEGIN\n" not in out:
        raise RuntimeError("Docker workspace / patch error: " + out[-500:])
    out = out.partition("A7_CHECK_BEGIN\n")[-1]
    status = "unknown"
    if p.returncode == 0 and (kind == "probe" or re.search(r"\b[1-9]\d* passed\b", out)):
        status = "pass"
    elif p.returncode == 1 and not re.search(
        r"(ModuleNotFoundError|ImportError|SyntaxError|FileNotFoundError|PermissionError|NameError|ConnectionError|ERROR collecting)", out
    ):
        if (kind == "probe" and "Traceback " in out) or (kind == "pytest" and re.search(r"\b[1-9]\d* failed\b", out)):
            status = "fail"
    return {"status": status, "output": out[-2200:], "returncode": p.returncode}


def verdict(pairs):
    if any(p["before"] == "pass" and p["after"] == "fail" for p in pairs):
        return "REGRESSION"
    if any(p["before"] == p["after"] == "fail" and p["role"] == "issue" for p in pairs):
        return "FAILED"
    if any("unknown" in (p["before"], p["after"]) for p in pairs):
        return "UNKNOWN"
    fixed = any(p["role"] == "issue" and p["before"] == "fail" and p["after"] == "pass" for p in pairs)
    kept = any(p["role"] == "control" and p["before"] == p["after"] == "pass" for p in pairs)
    return "VERIFIED" if fixed and kept else "UNKNOWN"


class Checks:
    def __init__(self, task, limit, deadline, event, runner=docker_run, *,
                 validate_probes=False, qualify_evidence=False, allowed_packages=None, require_coverage=False):
        self.task, self.limit, self.deadline = task, limit, deadline
        self.event, self.runner = event, runner
        self.validate_probes = validate_probes
        self.qualify_evidence = qualify_evidence
        self.require_coverage = require_coverage
        self.allowed_packages = set(allowed_packages or ())
        self.cache, self.specs, self.rejected = {}, {}, []
        self.runs = 0

    def observe(self, patch, kind, body):
        key = (digest(patch), kind, body)
        if key not in self.cache:
            room = int(self.deadline - time.monotonic()) - 13
            if room < 2 or self.runs >= self.limit:
                raise ValueError("Check budget exhausted. Inspect saved evidence and finish.")
            self.runs += 1
            result = self.runner(self.task, patch, kind, body, min(room, 45))
            self.cache[key] = result
            self.event("check", sha=key[0], kind=kind, body=body, **result)
        return self.cache[key]

    def run(self, patch, kind, body, role):
        command(kind, body)
        if role not in ("issue", "control"):
            raise ValueError("Use issue or control")
        if self.validate_probes and kind == "probe" and self.allowed_packages:
            validate_probe(body, self.allowed_packages)
        if self.specs.get((kind, body)) not in (None, role):
            raise ValueError("Check role is fixed")
        base = self.observe("", kind, body)
        if self.qualify_evidence:
            ok, reason = qualify_check(role, kind, base)
            if not ok:
                self.rejected.append({"kind": kind, "role": role, "reason": reason, "base": base})
                self.event("check_rejected", kind=kind, role=role, reason=reason, base_status=base.get("status"))
                return {"original": base, "candidate": None, "verdict": self.status(patch),
                        "qualified": False, "rejected_reason": reason}
        self.specs[(kind, body)] = role
        now = self.observe(patch, kind, body)
        out = {"original": base, "candidate": now, "verdict": self.status(patch)}
        if self.qualify_evidence:
            out["qualified"] = True
        return out

    def pairs(self, patch):
        rows = []
        for (kind, body), role in self.specs.items():
            def check_status(diff):
                return self.cache.get((digest(diff), kind, body), {}).get("status", "unknown")
            rows.append({"before": check_status(""), "after": check_status(patch), "role": role})
        return rows

    def gap(self, patch):
        if self.require_coverage and patch and verdict(self.pairs(patch)) == "VERIFIED":
            return coverage_gap(patch, self.passing_bodies(patch, "issue"))
        return ""

    def status(self, patch):
        return verdict(self.pairs(patch)) if patch and not self.gap(patch) else "UNKNOWN"

    def passing_bodies(self, patch, role="issue"):
        sha = digest(patch)
        return [body for (kind, body), r in self.specs.items()
                if r == role and self.cache.get((sha, kind, body), {}).get("status") == "pass"]

    def refresh(self, patch):
        for kind, body in self.specs:
            self.observe(patch, kind, body)
