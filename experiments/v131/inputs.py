"""Keep the same high-risk development cases and two verified, autonomous drafts."""

import ast
import json
import re
from pathlib import Path

from experiments.v9.workspace import command
from experiments.v10.sandbox import sandbox
from experiments.v11.checks import sources
from experiments.v12.paired import packages_for
from experiments.v13.cohort import ROOT, cohort, emit, read, sha
from experiments.v13.score import Batch, verify

BASELINE = "ce7548b598eb7350c26468d0415fd1ab7b24d6e0bba0a95d789b6e26f2917860"
FIRST = "2188d51055c79070f4fbd9b77b39acd77049911613a09f017da9e09597a88414"
WORK = ROOT / "runs/v131"
OUT = WORK / "dev-01"
BATCH = Batch(ROOT, "review-01")


def drafts() -> list[dict]:
    selected, full = cohort()
    pair, _ = verify(Batch(ROOT, "dev-01"))
    previous = (ROOT / "runs/v12/freeze-dev-01-guarded/predictions.jsonl").read_bytes()
    if pair.sha256 != FIRST or sha(previous) != BASELINE or pair.ids != [r["instance_id"] for r in selected]:
        raise ValueError("Wrong development inputs")
    current = {r["instance_id"]: r["model_patch"] for r in map(json.loads, previous.splitlines())}
    first = {r["instance_id"]: r["model_patch"] for r in map(json.loads, pair.predictions["member-a"].splitlines())}
    if current.keys() != full.keys() or len(current) != 23 or len(first) != 5:
        raise ValueError("Development coverage changed")
    tasks = []
    for row in selected:
        case = row["instance_id"]
        packages = packages_for(current[case])
        if not packages or packages != packages_for(first[case]):
            raise ValueError("Drafts disagree on the target package")
        tasks.append(row | {"current": current[case], "first": first[case], "packages": sorted(packages)})
    return tasks


def source_view(env, row: dict, targets: list[str]) -> str:
    """Provide only original source and examples, never proposed edits or verdicts."""
    parts = []
    for pkg in row["packages"]:
        for path in (f"{pkg}/__init__.py", f"src/{pkg}/__init__.py"):
            if command(env, ["git", "ls-files", "--", path]).strip():
                parts.append(path + "\n" + command(env, ["git", "show", "HEAD:" + path]).decode()[:1050])
    centers = {}
    for key in ("current", "first"):
        for path, starts in sources(row[key]).items():
            centers.setdefault(path, set()).update(starts)
    for path, starts in sorted(centers.items()):
        lines = command(env, ["git", "show", "HEAD:" + path]).decode().splitlines()
        indices = set(range(min(14, len(lines))))
        for start in sorted(starts)[:3]:
            indices.update(range(max(0, start - 18), min(len(lines), start + 23)))
        parts.append(path + "\n" + "\n".join(lines[i] for i in sorted(indices))[:3400])
    examples = []
    words = set(re.findall(r"[A-Za-z]\w{3,}", row["problem_statement"].lower()))
    for path in list(dict.fromkeys(t.split("::")[0] for t in targets))[:6]:
        if not re.fullmatch(r"[\w./-]+\.py", path) or ".." in path:
            raise ValueError("Unexpected test path")
        raw = command(env, ["git", "show", "HEAD:" + path]).decode()
        lines = raw.splitlines()
        for node in ast.walk(ast.parse(raw)):
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test"):
                block = "\n".join(lines[node.lineno - 1 : node.end_lineno])[:1150]
                terms = set(re.findall(r"[A-Za-z]\w{3,}", block.lower()))
                rank = len(terms & words) + sum(4 for term in words if term in node.name.lower())
                examples.append((rank, path, block))
    selected = [path + "\n" + code for _, path, code in sorted(examples, reverse=True)[:4]]
    return "\n\n".join(parts)[:8300] + "\nExamples from unmodified checkout\n" + "\n\n".join(selected)


def prepare(row: dict, nodes: list[str], dest: Path) -> dict:
    dest.mkdir(parents=True)
    with sandbox(row) as env:
        context = source_view(env, row, nodes)
    record = {"id": row["instance_id"], "head": row["base_commit"], "context": context, "targets": nodes}
    emit(dest / "context.json", record)
    return record


def original(row: dict, folder: Path) -> str:
    info = read(folder / "context.json")
    if (info["id"], info["head"]) != (row["instance_id"], row["base_commit"]):
        raise ValueError("Mismatched development context")
    return info["context"]
