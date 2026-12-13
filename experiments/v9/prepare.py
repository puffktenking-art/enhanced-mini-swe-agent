"""Build unassisted, paired regression evidence from the problem, Git and original draft."""

import re
from collections import Counter
from pathlib import Path

import typer

from experiments.v9.repository import run_targets, select_targets
from experiments.v9.workspace import batch, checkout, command, dataset, identifiers, image_id, package, sha, write
from minisweagent.enhanced.issue import analyze, plan_reproduction


def relevant(issue, draft: str, env, repo: str) -> tuple[dict, dict]:
    """Rank project files with diff context, traceback locations and repository symbols."""
    all_paths = command(env, ["git", "ls-files", "--", "*.py"]).decode().splitlines()
    paths = []
    for path in all_paths:
        try:
            if package(path) in identifiers(repo):
                paths.append(path)
        except ValueError:
            continue
    weight = Counter()
    centers = {p: Counter() for p in paths}
    changed = None
    for line in draft.splitlines():
        if line.startswith("+++ b/"):
            changed = line[6:]
            if changed in centers:
                weight[changed] += 800
        if changed in centers and (m := re.match(r"^@@ -(\d+)", line)):
            centers[changed][max(int(m[1]), 1)] += 100
    for filename, lineno in re.findall(r"([\w./-]+\.py)[\",: ]+(?:line )?(\d+)", issue.raw_issue):
        for path in paths:
            if filename.endswith(path):
                weight[path] += 55
                centers[path][int(lineno)] += 42

    hints = issue.raw_issue[:1600] + "\n" + issue.raw_issue[-1000:]
    terms = list(
        dict.fromkeys(
            [v for v in re.findall(r"\b(?:[A-Z]\d{3,5}|[A-Z][a-z]\w*[A-Z]\w*|[a-z]\w*_\w+|[A-Za-z]\w+(?=\())\b", hints)]
            + [v.rsplit(".", 1)[-1] for v in issue.symbols if v]
        )
    )
    terms = [t for t in terms if 2 <= len(t) <= 70 and re.fullmatch(r"[A-Za-z_]\w*", t)][:18]
    if terms:
        expr = r"\b(" + "|".join(terms) + r")\b"
        result = env.execute({"command": "git grep -n -E '" + expr + "' -- '*.py' | head -n 1500"}, timeout=12)
        counts = Counter()
        for line in result["output"].splitlines():
            found = re.match(r"^([^:]+):(\d+):(.*)", line)
            if not found or found[1] not in centers:
                continue
            path, n, body = found[1], int(found[2]), found[3]
            scores = re.findall(expr, body)
            strength = 7 if re.match(r"^\s*(class|def) ", body) else 1
            if counts[path] < 100:
                weight[path] += min(3, len(scores)) * strength
                counts[path] += 1
            centers[path][n] += strength

    for p in paths:
        if Path(p).stem.lower() in hints.lower() and len(Path(p).stem) > 3:
            weight[p] += 15
    if not weight:
        for p in sorted(paths, key=lambda x: (len(x), x))[:4]:
            weight[p] += 1
    files = {}
    locations = {}
    for path, _ in weight.most_common(6):
        text = command(env, ["cat", path]).decode("utf-8", errors="strict")
        if len(text) > 600_000:
            continue
        files[path] = text
        locations[path] = [n for n, _ in centers[path].most_common(12)]
    return files, locations


def test_changes(before: dict, after: dict) -> dict:
    passed = {k for k, v in before.items() if v == "passed"}
    return {
        "passed_on_base": len(passed),
        "regressions": sorted(k for k in passed if after.get(k) == "failed"),
        "lost": sorted(k for k in passed if after.get(k) not in {"failed", "passed"}),
        "retained": sum(after.get(k) == "passed" for k in passed),
    }


def prepare(row, out):
    image = image_id(row["instance_id"])
    statement = row["problem_statement"]
    patch = row["draft"]
    issue = analyze(statement)
    plan = plan_reproduction(issue, row["repo"])
    write(out / "issue.json", issue.model_dump())
    write(out / "reproduction.json", plan.model_dump())
    base, prior = out / "base", out / "draft"
    base.mkdir()
    prior.mkdir()
    with checkout(row, image) as env:
        files, locations = relevant(issue, patch.decode(), env, row["repo"])
        write(out / "source.json", files)
        targets = select_targets(env, statement, patch.decode(), limit=24)
        write(
            out / "inputs.json",
            {
                "image": image,
                "base_commit": row["base_commit"],
                "draft_sha256": sha(patch),
                "targets": targets,
                "locations": locations,
                "files": {k: sha(v.encode()) for k, v in files.items()},
            },
        )
        controls = run_targets(env, targets, base)
    if patch and targets:
        with checkout(row, image, patch) as env:
            observed = run_targets(env, targets, prior)
    else:
        observed = controls.copy()
    result = test_changes(controls, observed)
    return {
        "status": "empty"
        if not patch
        else (
            "regression"
            if result["regressions"]
            else ("insufficient" if not result["passed_on_base"] or result["lost"] else "no_regression")
        ),
        "summary": result,
        "base": controls,
        "draft": observed,
    }


def main(name: str, workers: int = typer.Option(3, min=1, max=4), only: str = ""):
    rows = dataset()
    if only:
        rows = {case: rows[case] for case in only.split(",")}
    batch(rows, name, prepare, workers)


if __name__ == "__main__":
    typer.run(main)
