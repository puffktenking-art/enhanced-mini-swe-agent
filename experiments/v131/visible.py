"""Replay V12.1's fixed visible development tests and protect established passes."""

import json
from pathlib import Path

from experiments.v9.repository import _valid
from experiments.v10.sandbox import cases
from experiments.v11 import visible

ROOT = Path(__file__).resolve().parents[3]


def _read(path: Path) -> dict:
    if path.resolve() != path.absolute() or not path.is_file():
        raise ValueError("Expected local visible evidence")
    return json.loads(path.read_bytes())


def _targets(row: dict, catalog: list[dict], root: Path) -> list[str]:
    case = row.get("instance_id")
    pinned = next((r for r in catalog if r["instance_id"] == case), None)
    if (
        pinned is None
        or row.get("split", "dev") != "dev"
        or any(row.get(k) != pinned[k] for k in ("image", "base_commit"))
        or row.get("problem_statement", pinned["problem_statement"]) != pinned["problem_statement"]
    ):
        raise ValueError("Expected a pinned development task")
    record = _read(root / "runs/v12/alternatives-01" / case / "summary.json")
    previous = root / "runs/v11/visible-01" / case
    plan, summary = _read(previous / "plan.json"), _read(previous / "summary.json")
    nodes = record["targets"]
    if (
        any(record[k] != pinned[k] for k in ("instance_id", "image", "base_commit"))
        or not isinstance(nodes, list)
        or len(nodes) != 32
        or not all(isinstance(n, str) and _valid(n) for n in nodes)
        or len(set(nodes)) != len(nodes)
        or any(
            old["instance_id"] != case or old["targets"] != nodes or old["sha256"] != record["draft_sha256"]
            for old in (plan, summary)
        )
    ):
        raise ValueError("Visible development targets changed")
    return nodes


def targets(row: dict) -> list[str]:
    return _targets(row, cases(ROOT), ROOT)


def measure(row: dict, patch: str, folder: Path) -> dict[str, str]:
    """An empty patch measures HEAD. Every side uses a new restricted V11 sandbox."""
    if not isinstance(patch, str) or (patch and not patch.strip()):
        raise ValueError("Expected a source patch or an empty string for HEAD")
    nodes = targets(row)
    if folder.resolve() != folder.absolute():
        raise ValueError("Expected a local evidence directory")
    results = visible.measure(row, patch, nodes, folder)
    if _read(folder / "repository.json")["tests"] != results:
        raise ValueError("Visible evidence disagrees with execution")
    return results


def compare(base: dict[str, str], current: dict[str, str], candidate: dict[str, str]) -> dict:
    """Keep every pass seen on either HEAD or the incumbent, including previously lost passes."""
    if not base or any(not isinstance(name, str) or not name.strip() for name in base):
        raise ValueError("Expected nonempty visible targets")
    for side in (base, current, candidate):
        if side.keys() != base.keys() or any(s not in visible.STATUSES for s in side.values()):
            raise ValueError("Inconsistent visible test results")
    regressions, restored = [], []
    for node in base:
        before, incumbent, after = base[node], current[node], candidate[node]
        if "passed" in (before, incumbent) and after != "passed":
            regressions.append(node)
        if before == after == "passed" and incumbent != "passed":
            restored.append(node)
    return {"allowed": not regressions, "regressions": regressions, "restored": restored}
