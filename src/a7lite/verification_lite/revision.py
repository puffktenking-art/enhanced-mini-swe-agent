"""Local checks for probe quality and snapshot evidence. Never execute probe text here."""

import ast
import re

from ..workspace import digest
from .differential import FIXED, PATCH_FAILURE, UNCERTAIN, error_signature
from .evidence import EvidenceStore
from .qualification import FRAME_RE

BEHAVIOR = """
Infer the expected public behavior and one neighboring behavior from the issue and source.
Reproduce the actual operation and assert its result. Exercise a boundary case in the same probe if useful.
Preserve other outputs and errors. Verify the API signature before blaming a patch for probe errors."""


def probe_frame(result):
    frames = FRAME_RE.findall(result.get("output") or "")
    if frames and frames[-1][0].endswith("probe.py"):
        return int(frames[-1][1]), frames[-1][2].strip()
    return None, ""


def weak_reason(body, base, patch):
    line, _ = probe_frame(base)
    for node in ast.parse(body).body:
        if isinstance(node, ast.Assert) and node.lineno <= (line or 0) <= node.end_lineno:
            calls = [
                t.func.id for t in ast.walk(node.test) if isinstance(t, ast.Call) and isinstance(t.func, ast.Name)
            ]
            if any(c in {"hasattr", "callable", "dir"} for c in calls):
                return "The failing assertion checks API presence. Exercise the operation and assert its output."
    added = "\n".join(s[1:] for s in patch.splitlines() if s.startswith("+") and not s.startswith("+++"))
    if re.search(
        r"""(?:filterwarnings|simplefilter)\(\s*['"]ignore|except\s+(?:Base)?Exception\s*:\s*pass""", added
    ):
        return "Broad suppression can hide side effects. Check observable results and unrelated diagnostics."
    return ""


def uncertain(reason):
    return {
        "classification": UNCERTAIN,
        "valid": False,
        "signature": "uncertain|" + reason,
        "summary": reason,
        "retry_action": "check_test",
    }


def revise(info, kind, role, body, base, now, patch, behavior, reconcile):
    if not patch:
        return info
    if (
        reconcile
        and base["status"] == "pass"
        and now["status"] == "fail"
        and info["classification"] != "ENV_ERROR"
    ):
        # Never excuse a newly failing control as a fixture typo.
        return {
            "classification": "REGRESSION",
            "valid": True,
            "signature": error_signature(now, "REGRESSION"),
            "summary": "Previously passing control failed. Check the change.",
            "retry_action": "fix_patch",
        }
    if kind != "probe" or role != "issue":
        return info
    if behavior and info["classification"] == FIXED:
        reason = weak_reason(body, base, patch)
        if reason:
            return uncertain(reason)
    if reconcile and info["classification"] == PATCH_FAILURE:
        line, helper = probe_frame(now)
        msg = now.get("output", "")
        if line and (
            re.search(r"ValueError: (?:not enough|too many) values to unpack", msg)
            or (helper != "<module>" and "invalid literal for int()" in msg)
        ):
            return uncertain("Check the probe's conversion or unpacking against the API. Keep the patch for now.")
    return info


def conflicting_expectation(old, new, line):
    """Match changed literal expectations only with identical setup and a retained later assertion."""
    a, b = ast.parse(old).body, ast.parse(new).body
    for i, (left, right) in enumerate(zip(a, b)):
        if ast.dump(left) == ast.dump(right):
            continue
        if not (isinstance(left, ast.Assert) and isinstance(right, ast.Assert) and left.lineno == line):
            return False
        x, y = left.test, right.test
        if not all(
            isinstance(t, ast.Compare)
            and len(t.ops) == 1
            and isinstance(t.ops[0], ast.Eq)
            and all(
                isinstance(n, (ast.Constant, ast.Tuple, ast.List, ast.Load)) for n in ast.walk(t.comparators[0])
            )
            for t in (x, y)
        ):
            return False
        return (
            ast.dump(x.left) == ast.dump(y.left)
            and ast.dump(x.comparators[0]) != ast.dump(y.comparators[0])
            and len(b) >= len(a)
            and any(isinstance(n, ast.Assert) for n in a[i + 1 :])
            and all(ast.dump(u) == ast.dump(v) for u, v in zip(a[i + 1 :], b[i + 1 :]))
        )
    return False


class RevisionStore(EvidenceStore):
    """Keep raw outcomes and flag contradictory probes only within the same patch."""

    def __init__(self):
        super().__init__()
        self.lines = {}

    def reconcile(self, sha, body, now):
        entries = self.by_sha[sha]
        entry = entries["probe", body]
        if entry["classification"] == PATCH_FAILURE:
            self.lines[sha, body] = probe_frame(now)[0]
        if entry["classification"] not in (FIXED, PATCH_FAILURE):
            return []
        updated = []
        for (kind, other), row in entries.items():
            if kind != "probe" or row["role"] != "issue" or other == body:
                continue
            if {row["classification"], entry["classification"]} != {FIXED, PATCH_FAILURE}:
                continue
            old, new = (other, body) if row["classification"] == PATCH_FAILURE else (body, other)
            if conflicting_expectation(old, new, self.lines.get((sha, old))):
                # This is ambiguity, never evidence that a changed expectation is correct.
                entries["probe", old] = entries["probe", old] | uncertain("Conflicting probe expectations")
                updated.append(digest(old)[:12])
        return updated

    def snapshot_summary(self, sha, has_patch=True, coverage_gap=None):
        result = super().snapshot_summary(sha, has_patch, coverage_gap)
        if result["status"] == "VERIFIED" and (result["uncertain"] or result["env_errors"]):
            result["status"] = "PARTIAL"
        return result

    def choose(self, patches, active, gap_fn=None):
        """Use tested snapshots for recovery. Keep the agent's choice on ties."""
        ranked = []
        for ver, patch in patches.items():
            if not patch:
                continue
            s = self.snapshot_summary(digest(patch), coverage_gap=gap_fn(patch) if gap_fn else None)
            tested = bool(s["issue_fixed"] or s["control_passed"] or s["valid_failures"])
            key = (
                not s["regressions"],
                s["status"] == "VERIFIED",
                bool(s["issue_fixed"]),
                bool(s["control_passed"]),
                tested,
                -s["valid_failures"],
                ver == active,
            )
            ranked.append((key, ver, s))
        if not ranked:
            return "base", self.snapshot_summary(digest(""), False)
        _, ver, summary = max(ranked, key=lambda r: r[0])
        return ver, summary
