"""Replay focused public test nodes on clean checkouts before accepting a submission."""

import argparse
import re
from dataclasses import asdict
from pathlib import Path, PurePosixPath

from b42_sources import read, sha, write
from b_runtime import apply_source, pipe, public_task, workspace

from minisweagent.enhanced.repair.review import Check, EvidenceController, Kind, Status, digest
from minisweagent.enhanced.review_agent import Assessment

ADDRESS = re.compile(r"(?m)^(?:#\d+|Related public test \(verify\):) ([\w./-]+\.py):\d+(?:-\d+)? ([\w.]+)\s*$")


def public_nodes(text: str) -> tuple[str, ...]:
    names = []
    for path, symbol in ADDRESS.findall(text):
        p = PurePosixPath(path)
        parts = symbol.split(".")
        if (
            path.startswith(("/", "-", "."))
            or ".." in p.parts
            or p.as_posix() != path
            or not (
                p.stem.startswith("test_") or p.stem.endswith("_test") or {"tests", "test", "testing"} & set(p.parts)
            )
            or not parts[-1].startswith("test_")
            or not all(name.isidentifier() for name in parts)
        ):
            continue
        node = "::".join([path, *parts])
        if node not in names:
            names.append(node)
    return tuple(names[:2])


def outcome(result: dict) -> dict:
    rc, text = result["returncode"], result["output"]
    # A skipped test, collection failure or timeout gives no behavioral evidence.
    passed = re.search(r"\b([1-9]\d*) passed\b", text)
    failures = re.findall(r"(?m)^FAILED (\S+)", text)
    state = Status.UNKNOWN
    if rc == 0 and passed:
        state = Status.PASS
    elif rc == 1 and failures:
        state = Status.FAIL
    return {
        "status": state,
        "exit": rc,
        "passed": int(passed[1]) if passed else 0,
        "failed": failures[:4],
        "output": text[-1100:],
    }


def run_test(env, node: str) -> dict:
    cmd = 'exec 2>&1; python -B -m pytest -q -ra --tb=short --color=no -- "$1"'
    return outcome(pipe(env, ["bash", "-c", cmd, "_", node], b"", timeout=40))


def compare_node(node: str, before: dict, after: dict, candidate: str) -> Check:
    old, new = Status(before["status"]), Status(after["status"])
    if old == Status.PASS and new == Status.PASS and before["passed"] != after["passed"]:
        new = Status.UNKNOWN
    kind = Kind.REGRESSION if old == Status.PASS else Kind.SMOKE
    if new == Status.UNKNOWN:
        kind = Kind.TEST_ERROR
    return Check(node, candidate, digest(node), digest(node), old, new, kind)


class PublicRegression:
    """Only a newly failing public test can reject an otherwise valid patch. Passing is not a fix verdict."""

    def __init__(self, task: dict, pin: dict, text: str):
        self.task, self.pin, self.nodes = task, pin, public_nodes(text)
        self.original = {}
        self.controller = EvidenceController(regressions=frozenset(self.nodes), prefer_latest=True)
        self.audit = []

    def __call__(self, diff: str) -> Assessment:
        candidate = digest(diff)
        checks, notes = [], []
        with workspace(self.task, self.pin) as active:
            valid, reason = apply_source(active, diff)
            if not valid:
                return Assessment((), False, reason)
            if self.nodes and not self.original:
                with workspace(self.task, self.pin) as base:
                    self.original = {node: run_test(base, node) for node in self.nodes}
            for node in self.nodes:
                before = self.original[node]
                after = run_test(active, node)
                check = compare_node(node, before, after, candidate)
                self.audit.append({"candidate": candidate, "node": node, "before": before, "after": after})
                checks.append(check)
                if check.kind == Kind.REGRESSION and check.after == Status.FAIL:
                    notes.append(f"{node} passed on the original but failed on this exact patch.\n" + after["output"])
        return Assessment(tuple(checks), True, "\n".join(notes), actionable=bool(notes))


def audit(data: Path, folder: Path, dest: Path):
    record = read(folder / "result.json")
    key = record["instance_id"]
    task = public_task(data, key)
    diff = folder / "prediction.patch"
    if record["revision"] != task["base_commit"] or record["patch_sha256"] != sha(diff):
        raise ValueError("Run mismatch")
    text = (folder / "hints.txt").read_text(encoding="utf-8")
    verifier = PublicRegression(task, record["pin"], text)
    if not verifier.nodes:
        print(key, "no suggested public test", flush=True)
        return
    path = dest / key / record["arm"] / "replay.json"
    identity = {"patch": sha(diff), "script": sha(Path(__file__)), "nodes": list(verifier.nodes), "pin": record["pin"]}
    if path.exists():
        result = read(path)
        if result["identity"] != identity:
            raise ValueError("Replay inputs changed")
    else:
        assessment = verifier(diff.read_bytes().decode())
        result = {"identity": identity, "audit": verifier.audit, "assessment": asdict(assessment)}
        write(path, result)
    print(key, [(x["before"]["status"], x["after"]["status"]) for x in result["audit"]], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("folders", nargs="+", type=Path)
    args = parser.parse_args()
    for folder in args.folders:
        audit(args.data, folder, args.out)
