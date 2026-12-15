"""Prepare a fixed Test pilot from problem statements and pinned source commits."""
import argparse
import csv
import json
import os
import re
import subprocess
from collections import Counter
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT.parent
DATA = HOME / "benchmark-test-pilot"
SOURCE = HOME / "bench/data/agent-view-test.jsonl"
MANIFEST = ROOT / "configs/test-pilot.json"
FIELDS = ("instance_id", "repo", "base_commit", "problem_statement")
IMPORTS = {"django/django": "django", "sympy/sympy": "sympy",
           "scikit-learn/scikit-learn": "sklearn", "sphinx-doc/sphinx": "sphinx"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def exposure():
    """Count identifiable local usage from completed or prepared earlier test cohorts."""
    seen = {p.name for p in (HOME / "benchmark-test").iterdir() if p.is_dir()}
    for path in (HOME / "bench/runs").glob("*/test30.json"):
        seen.update(row["instance_id"] for row in read(path))
    for path in (HOME / "bench/runs").rglob("predictions.jsonl"):
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if line.strip():
                item = json.loads(line)
                if item.get("instance_id"):
                    seen.add(item["instance_id"])
    return seen


def category(title):
    for pattern, label in (
        (r"\b(config|option|setting|parameter|compatible|support|default|deprecated)\w*", "配置与接口兼容"),
        (r"\b(error|exception|raise|warning|validation|invalid|crash)\w*", "输入验证与异常"),
        (r"\b(render|print|display|heading|directive|document|plot|legend|style|format)\w*", "文档与输出"),
        (r"\b(wrong|incorrect|result|math|matrix|numeric|calculation|simplif|accurac)\w*", "计算与结果"),
    ):
        if re.search(pattern, title, re.I):
            return label
    return "其他行为或需人工判断"


def load():
    rows = [json.loads(line) for line in SOURCE.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    tasks = {t["instance_id"]: {key: t[key] for key in FIELDS} for t in rows}
    if len(rows) != 300 or len(tasks) != len(rows):
        raise ValueError("Unexpected local Test metadata")
    chosen = read(MANIFEST)
    ids = [row["id"] for row in chosen]
    if len(set(ids)) != len(ids) or not set(ids) <= tasks.keys():
        raise ValueError("Invalid or duplicate pilot task IDs")
    seen = exposure()
    if overlap := seen.intersection(ids):
        raise ValueError("Pilot overlaps older recorded Test cohorts: " + ", ".join(sorted(overlap)))
    return tasks, chosen, seen


def catalog(tasks, chosen, seen):
    destination = ROOT / "reports/test-catalog.csv"
    destination.parent.mkdir(exist_ok=True)
    stratum = {row["id"]: row["stratum"] for row in chosen}
    kinds = Counter()
    with destination.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(("instance_id", "repo", "title", "title_category", "seen_in_local_history", "pilot_stratum"))
        for ident, t in tasks.items():
            title = t["problem_statement"].strip().splitlines()[0]
            kind = category(title)
            kinds[kind] += 1
            if title.lstrip().startswith(("=", "+", "-", "@")):
                title = "'" + title
            writer.writerow((ident, t["repo"], title, kind, "yes" if ident in seen else "", stratum.get(ident, "")))
    print("Test tasks:", len(tasks), "prior local cohort:", len(tasks.keys() & seen), flush=True)
    for name, n in kinds.most_common():
        print(name, n)
    print("Catalog:", destination)


def git(repo, *argv):
    return subprocess.run(["git", "-C", str(repo), "-c", "credential.helper=", *argv],
                          env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
                          check=True, text=True, capture_output=True, timeout=150).stdout.strip()


def checkout(tasks, chosen):
    for row in chosen:
        ident = row["id"]
        info = tasks[ident]
        repo_path, commit = info["repo"], info["base_commit"]
        if not (re.fullmatch(r"[\w.-]+/[\w.-]+", repo_path) and re.fullmatch(r"[a-f0-9]{40}", commit)
                and re.fullmatch(r"[\w.-]+__[\w.-]+-\d+", ident)):
            raise ValueError("Invalid repository or commit in frozen sample")
        folder = DATA / ident
        repo = folder / "repo"
        repo.mkdir(parents=True, exist_ok=True)
        if not (repo / ".git").exists():
            git(repo, "init", "--quiet", "--template=")
        try:
            tree = git(repo, "rev-parse", "--verify", commit+"^{tree}")
        except subprocess.CalledProcessError:
            print("Fetching pinned source:", ident, flush=True)
            git(repo, "fetch", "--quiet", "--depth", "1", "--no-tags", f"https://github.com/{repo_path}.git", commit)
            tree = git(repo, "rev-parse", "--verify", commit+"^{tree}")
        if not re.fullmatch(r"[a-f0-9]{40}", tree):
            raise ValueError("Could not verify source tree")
        (folder / "task.json").write_text(json.dumps(info, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
        print(ident, "source verified", tree, flush=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["plan", "checkout", "verify"])
    args = p.parse_args()
    tasks, chosen, seen = load()
    if args.action == "plan":
        catalog(tasks, chosen, seen)
        for row in chosen:
            print(row["id"], row["stratum"])
        return
    if args.action == "checkout":
        checkout(tasks, chosen)
        return
    sys.path.insert(0, str(ROOT / "src"))
    from a7lite.verification import docker_run
    from a7lite.workspace import load_task
    for row in chosen:
        ident = row["id"]
        task, _ = load_task(DATA, ident)
        if {key: task[key] for key in FIELDS} != tasks[ident]:
            raise ValueError("Prepared task metadata differs from frozen Test input")
        module = IMPORTS[task["repo"]]
        probe = f"import os\nimport {module}\nassert os.getcwd() == '/testbed'"
        res = docker_run(task, "", "probe", probe, data=DATA)
        if res.get("status") != "pass":
            raise RuntimeError(f"{ident}: isolated Docker preflight failed: {res.get('output', '')[-500:]}")
        print(ident, "Docker and pinned tree verified", flush=True)


if __name__ == "__main__":
    main()
