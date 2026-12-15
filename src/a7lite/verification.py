"""Fresh networkless containers. No host mounts, API credentials or reference patches."""
import ast
import base64
import os
import re
import shlex
import subprocess
import time
import uuid
from functools import partial
from .evidence import qualify_check
from .issue.quality import coverage_gap, packages, validate_probe
from .verification_lite import EvidenceStore, FeedbackCompressor, classify_pair, preflight_check, qualify_execution
from .workspace import digest
from .isolation import DEFAULT_DATA, GIT_MOUNT, bootstrap
from .verification_lite.revision import RevisionStore, revise
from .verification_lite.issue_match import matches_issue
from .verification_lite.lean_checks import PROBE_WRAPPER, pytest_command
from .verification_lite.balance import outdated_probe


ASSERTIONS_PASSED = "A7_PROBE_ASSERTIONS_PASSED"


def command(kind, body, *, lean=False):
    if not 0 < len(body) <= 4000:
        raise ValueError("Expected a short check")
    if kind == "probe":
        try:
            tree = ast.parse(body)
        except SyntaxError as exc:
            raise ValueError(f"Probe syntax error on line {exc.lineno}") from None
        if lean:
            if not any(isinstance(n, ast.Assert) and not isinstance(n.test, ast.Constant)
                       for n in ast.walk(tree)):
                raise ValueError("Assert an observable result. Assertions inside blocks are allowed.")
        elif not any(isinstance(n, ast.Assert) for n in tree.body):
            raise ValueError("Include a top-level assert on observable behavior")
        encoded = base64.b64encode(body.encode()).decode()
        if lean:
            return f"printf %s {encoded} | base64 -d > /tmp/a7_probe.py\npython -c " + shlex.quote(PROBE_WRAPPER)
        return (f"printf %s {encoded} | base64 -d > /tmp/a7_probe.py\n"
                "python -c \"exec(compile(open('/tmp/a7_probe.py').read(), 'probe.py', 'exec'))\"")
    if lean and kind == "pytest":
        return pytest_command(body)
    if kind == "pytest" and re.fullmatch(r"[\w./-]+\.py(?:::[\w.]+){0,2}", body) and ".." not in body and not body.startswith("/"):
        return "python -m pytest -q --disable-warnings --tb=short -- " + shlex.quote(body)
    raise ValueError("Use probe or one repository pytest path, optionally with ::Class::test")


def docker_run(task, patch, kind, body, seconds=45, *, data=DEFAULT_DATA, lean=False):
    docker = ["wsl.exe", "-d", "docker-d", "--", "docker"] if os.name == "nt" else ["docker"]
    name = "a7lite-" + uuid.uuid4().hex
    script = """set -e
export PATH=/opt/miniconda3/envs/testbed/bin:/opt/miniconda3/bin:$PATH
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH=/testbed:/testbed/src
""" + bootstrap(task, data)
    if patch:
        script += "printf %s " + base64.b64encode(patch.encode()).decode() + " | base64 -d | git apply -\n"
    script += "echo A7_CHECK_BEGIN\n" + command(kind, body, lean=lean) + "\n"
    argv = docker + ["run", "--pull=never", "--rm", "--network=none", "--name", name,
                     "--memory=3g", "--pids-limit=256", "--cpus=2", *GIT_MOUNT, "-i", "-w", "/testbed",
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
    if p.returncode == 0 and kind == "probe" and lean:
        if out.rstrip().endswith("\n" + ASSERTIONS_PASSED) or out.strip() == ASSERTIONS_PASSED:
            out = out.rstrip().removesuffix(ASSERTIONS_PASSED).rstrip()
            status = "pass"
        else:
            out += "\nNo observable assertion passed, or a failed assertion was caught. Check the probe."
    elif p.returncode == 0 and (kind == "probe" or re.search(r"\b[1-9]\d* passed\b", out)):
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
                 validate_probes=False, qualify_evidence=False, allowed_packages=None, require_coverage=False,
                 repo_files=None, lite_qualify=False, lite_diff=False, lite_evidence=False,
                 behavior=False, reconcile=False, p21=False, lean=False, balance=False, algo=False):
        self.task, self.limit, self.deadline = task, limit, deadline
        self.event, self.runner = event, runner
        self.validate_probes = validate_probes
        self.qualify_evidence = qualify_evidence
        self.require_coverage = require_coverage
        self.allowed_packages = set(allowed_packages or ())
        self.repo_files = set(repo_files or ())
        self.lite_qualify = lite_qualify
        self.lite_diff = lite_diff
        self.lite_evidence = lite_evidence
        self.behavior, self.reconcile = behavior, reconcile
        self.p21 = p21
        self.lean = lean
        self.balance = balance
        self.algo = algo
        if (lean or algo) and runner is docker_run:
            self.runner = partial(docker_run, lean=True)
        self.project_packages = packages(self.repo_files) if p21 else set()
        self.evidence_store = RevisionStore() if reconcile else (EvidenceStore() if lite_evidence else None)
        self.compressor = FeedbackCompressor() if lite_diff else None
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
        command(kind, body, lean=(self.lean or self.algo))
        if role not in ("issue", "control"):
            raise ValueError("Use issue or control")
        if self.lite_qualify:
            ok, reason = preflight_check(
                kind,
                body,
                repo_files=self.repo_files,
                allowed_packages=self.allowed_packages,
            )
            if not ok:
                self.rejected.append({"kind": kind, "role": role, "reason": reason, "preflight": True})
                self.event("check_rejected", kind=kind, role=role, reason=reason, preflight=True)
                return {"original": None, "candidate": None, "verdict": self.status(patch),
                        "qualified": False, "classification": "INVALID_TEST", "rejected_reason": reason}
        elif self.validate_probes and kind == "probe" and self.allowed_packages:
            validate_probe(body, self.allowed_packages)
        if self.specs.get((kind, body)) not in (None, role):
            raise ValueError("Check role is fixed")
        if self.evidence_store is not None:
            ok_budget, _, budget_msg = self.evidence_store.can_start_pair(
                self.limit - self.runs,
                (digest(""), kind, body) in self.cache,
                (digest(patch), kind, body) in self.cache,
            )
            if not ok_budget:
                self.event("check_rejected", kind=kind, role=role, reason=budget_msg, budget=True)
                raise ValueError(budget_msg)
        base = self.observe("", kind, body)
        matched_before = False
        def reported(result):
            return (self.p21 and role == "issue" and kind == "probe"
                    and matches_issue(self.task["problem_statement"], body, result, self.project_packages))
        if self.lite_qualify:
            ok, cat, reason = qualify_execution(kind, body, base, role, before_result=None)
            if not ok and cat == "INVALID_TEST" and reported(base):
                matched_before = ok = True
                self.event("issue_match", probe=digest(body)[:12], sha=digest(patch))
            if not ok:
                self.rejected.append({"kind": kind, "role": role, "reason": reason, "base": base, "classification": cat})
                self.event("check_rejected", kind=kind, role=role, reason=reason,
                           base_status=base.get("status"), classification=cat)
                return {"original": base, "candidate": None, "verdict": self.status(patch),
                        "qualified": False, "classification": cat, "rejected_reason": reason}
        elif self.qualify_evidence:
            ok, reason = qualify_check(role, kind, base)
            if not ok:
                self.rejected.append({"kind": kind, "role": role, "reason": reason, "base": base})
                self.event("check_rejected", kind=kind, role=role, reason=reason, base_status=base.get("status"))
                return {"original": base, "candidate": None, "verdict": self.status(patch),
                        "qualified": False, "rejected_reason": reason}
        self.specs[(kind, body)] = role
        if (self.reconcile or self.p21) and not patch:
            return dict(original=base, candidate=None, verdict="UNKNOWN",
                        classification="REPRODUCED" if role == "issue" else "BASE_CONTROL",
                        retry_action="rerun_after_edit")
        now = self.observe(patch, kind, body)
        out = {"original": base, "candidate": now, "verdict": self.status(patch)}
        if self.lite_diff or self.evidence_store is not None:
            diff_verdict = classify_pair(kind, body, role, base, now,
                                         matched_before=matched_before, matched_after=reported(now))
            if self.behavior or self.reconcile:
                diff_verdict = revise(diff_verdict, kind, role, body, base, now, patch, self.behavior, self.reconcile)
            if self.lite_diff:
                out["classification"] = diff_verdict["classification"]
                out["diff_summary"] = diff_verdict["summary"]
                out["retry_action"] = diff_verdict["retry_action"]
                if diff_verdict["classification"] in {"INVALID_TEST", "ENV_ERROR"}:
                    out["qualified"] = False
                # P2.1 only shortens identical results for the same patch in Agent.step.
                if not self.p21 and (compressed := self.compressor.annotate(diff_verdict)):
                    out["compressed_feedback"] = compressed
                    out["candidate"] = {
                        "status": now.get("status", "unknown"),
                        "returncode": now.get("returncode"),
                        "output": compressed,
                    }
            if self.evidence_store is not None:
                self.evidence_store.record(digest(patch), role, kind, body, diff_verdict)
                if self.reconcile and kind == "probe" and role == "issue":
                    conflicts = self.evidence_store.reconcile(digest(patch), body, now)
                    if conflicts:
                        out["conflicts"] = "Conflicting expected values for the same input. Verify the contract."
                        self.event("evidence_conflict", sha=digest(patch), probes=conflicts)
                        if not self.evidence_store.by_sha[digest(patch)][kind, body]["valid"]:
                            out.update(classification="UNCERTAIN", retry_action="check_test",
                                       diff_summary=out["conflicts"])
                if (self.behavior or self.reconcile) and out.get("classification") == "UNCERTAIN":
                    self.event("inconclusive", sha=digest(patch), reason=out["diff_summary"])
                if diff_verdict["classification"] in {"INVALID_TEST", "ENV_ERROR"}:
                    self.specs.pop((kind, body), None)
                out["verdict"] = self.status(patch)
                out["evidence_summary"] = self.evidence_store.snapshot_summary(
                    digest(patch), has_patch=bool(patch), coverage_gap=self.gap(patch)
                )
        elif self.qualify_evidence:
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
        if not (self.require_coverage and patch):
            return ""
        if self.evidence_store is not None:
            summary = self.evidence_store.snapshot_summary(digest(patch), has_patch=True)
            if summary["status"] == "VERIFIED":
                return coverage_gap(patch, self.passing_bodies(patch, "issue"))
            return ""
        if verdict(self.pairs(patch)) == "VERIFIED":
            return coverage_gap(patch, self.passing_bodies(patch, "issue"))
        return ""

    def status(self, patch):
        if not patch:
            return "UNKNOWN"
        if self.evidence_store is not None:
            summary = self.evidence_store.snapshot_summary(digest(patch), has_patch=True)
            raw = summary["status"]
            if raw == "VERIFIED":
                return "UNKNOWN" if self.gap(patch) else "VERIFIED"
            return "FAILED" if raw == "FAILED" else "UNKNOWN"
        return verdict(self.pairs(patch)) if not self.gap(patch) else "UNKNOWN"

    def passing_bodies(self, patch, role="issue"):
        sha = digest(patch)
        return [body for (kind, body), r in self.specs.items()
                if r == role and self.cache.get((sha, kind, body), {}).get("status") == "pass"]

    def refresh(self, patch):
        sha = digest(patch)
        base_sha = digest("")
        for kind, body in list(self.specs):
            if self.reconcile or self.p21:
                # Do not lose results of last-minute checks or replay obsolete probes.
                current = self.evidence_store.by_sha.get(sha, {})
                if (kind, body) in current:
                    continue
                if self.balance and kind == "probe" and self.specs[kind, body] == "issue":
                    old_base = self.cache.get((base_sha, kind, body), {})
                    newer = next((
                        candidate for (test_kind, candidate), row in current.items()
                        if test_kind == "probe" and row["classification"] == "FIXED"
                        and outdated_probe(body, old_base, candidate, self.cache.get((base_sha, kind, candidate), {}))
                    ), None)
                    if newer is not None:
                        self.event("superseded_probe", sha=sha, old=digest(body)[:12], active=digest(newer)[:12])
                        continue
                if self.evidence_store.can_start_pair(self.limit - self.runs, True, False)[0]:
                    self.run(patch, kind, body, self.specs[kind, body])
                continue
            if self.evidence_store is not None and self.evidence_store.is_invalid(kind, body):
                continue
            if self.evidence_store is not None:
                ok_budget, _, _ = self.evidence_store.can_start_pair(
                    self.limit - self.runs,
                    (digest(""), kind, body) in self.cache,
                    (digest(patch), kind, body) in self.cache,
                )
                if not ok_budget:
                    continue
            self.observe(patch, kind, body)
