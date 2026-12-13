"""Immutable paired probes for a single public development task."""

import json
from contextlib import ExitStack
from pathlib import Path

from experiments.v9.probe import run_probe, validate
from experiments.v9.workspace import command, package
from experiments.v10.sandbox import sandbox
from experiments.v10.score import digest, encode
from experiments.v11.checks import apply_source, sources
from minisweagent.enhanced.v12.witness import classify, meaningful

MAX_PAIRS = 4


def packages_for(patch: str) -> set[str]:
    try:
        return {package(path) for path in sources(patch)}
    except ValueError:
        return set()


def tree(env) -> str:
    """Read an index tree in a disposable development container."""
    return command(env, ["git", "write-tree"]).decode().strip()


def apply_indexed(env, patch: str, head: str) -> str:
    apply_source(env, patch, head)
    command(env, ["git", "add", "-u", "--"])
    return tree(env)


def probe(env, script: str, packages: set[str], out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=False)
    return run_probe(env, script, packages, out)


def observed(data: dict) -> dict:
    """Give the model only compact, structured diagnostics, never an evaluator log."""
    return {key: data[key] for key in ("status", "line", "error", "assertions")}


class PairedProbes:
    def __init__(self, row: dict, patch: str, workspace, initial: str, out: Path, stack: ExitStack):
        self.row, self.patch, self.workspace, self.initial = row, patch, workspace, initial
        self.out, self.stack = out, stack
        self.packages = packages_for(patch)
        self.base = self.draft = None
        self.trials: list[dict] = []
        self.calls = 0
        self.closed = False

    def __call__(self, script: str) -> str:
        self.calls += 1
        if self.calls > MAX_PAIRS:
            return "PAIR limit reached. Use verified evidence or abstain."
        if not self.packages:
            return "Unavailable package. Use any concrete visible regression or abstain."
        clean = self.workspace.execute({"command": "git diff --quiet --no-ext-diff --"})
        if self.closed or clean["returncode"] or tree(self.workspace) != self.initial:
            self.closed = True
            return "PAIR closed after an edit. Verify locally with ordinary bash commands."
        try:
            validate(script, self.packages)
        except ValueError as exc:
            return "Invalid PAIR. " + str(exc)[:100]
        if not meaningful(script, self.packages):
            return "Use a real project import, a call and a non-constant assertion."
        sha = digest(script.encode())
        if any(t["sha256"] == sha for t in self.trials):
            return "Duplicate check. Use evidence already obtained."
        if self.base is None:
            self.base = self.stack.enter_context(sandbox(self.row))
            self.draft = self.stack.enter_context(sandbox(self.row))
            apply_source(self.draft, self.patch, self.row["base_commit"])
        name = f"trial-{self.calls}"
        folder = self.out / name
        folder.mkdir()
        (folder / "check.py.txt").write_bytes(script.encode())
        a = probe(self.base, script, self.packages, folder / "base")
        b = probe(self.draft, script, self.packages, folder / "draft")
        kind = classify(a["status"], b["status"])
        record = {"name": name, "kind": kind, "sha256": sha, "base": a["status"], "draft": b["status"]}
        self.trials.append(record)
        (folder / "result.json").write_bytes(encode(record))
        return json.dumps({"original": observed(a), "draft": observed(b), "evidence": kind})


def verified_trials(out: Path, trials: list[dict]) -> list[dict]:
    result = []
    if len(trials) > MAX_PAIRS or len({t["sha256"] for t in trials}) != len(trials):
        raise ValueError("Repeated or excessive trials")
    for item in trials:
        if item["name"] not in {f"trial-{i}" for i in range(1, MAX_PAIRS + 1)}:
            raise ValueError("Invalid trial name")
        folder = out / item["name"]
        if (
            (folder / "result.json").read_bytes() != encode(item)
            or digest((folder / "check.py.txt").read_bytes()) != item["sha256"]
            or item["kind"] != classify(item["base"], item["draft"])
        ):
            raise ValueError("Changed trial")
        for side in ("base", "draft"):
            if json.loads((folder / side / "probe.json").read_bytes())["status"] != item[side]:
                raise ValueError("Changed trial outcome")
        if item["kind"] != "no_evidence":
            result.append(item)
    return result
