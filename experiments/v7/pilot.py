"""Dev-only pilot. No scoring inputs or host mounts in the task containers."""

import hashlib
import json
import logging
import re
import shlex
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from xml.etree import ElementTree

import typer
import yaml

from experiments.v7.gate import accept, failures, optional_probe
from experiments.visible_pair import checked, save
from minisweagent.agents.default import DefaultAgent
from minisweagent.environments.docker import DockerEnvironment

REPO = Path(__file__).resolve().parents[2]
ROOT = REPO.parent
SQL = "sqlfluff__sqlfluff-1625"
AST = "pylint-dev__astroid-1196"
CASES = {
    SQL: ("14e1a23a3166b9a645a16de96f694c77a5d4abb7", "src/sqlfluff/", "test/rules -k L031"),
    AST: ("39c2a9805970ca57093d32bbaf0e6a63e05041d8", "astroid/", "tests/unittest_python3.py -k unpack"),
}
EXAMPLES = {
    SQL: """
from sqlfluff.core import Linter
linter = Linter(dialect="tsql", rules=["L031"])
for query in ["SELECT [hello] FROM mytable", "SELECT a.[hello] FROM mytable AS a"]:
    result = linter.lint_string(query)
    if any(v.rule_code() != "L031" for v in result.violations):
        raise RuntimeError("unrelated diagnostic")
    assert not result.violations, (query, result.violations)
""",
    AST: """
from astroid import parse
from astroid.exceptions import AstroidIndexError
tree = parse("X = {'A':'B'}\\nY = {**X}\\nKEY = 'A'")
key = tree.body[2].value
for stmt in tree.body[:2]:
    assert stmt.value.getitem(key).value == "B"
try:
    parse("Z = {**unknown}").body[0].value.getitem(key)
except AstroidIndexError:
    pass
else:
    raise AssertionError("expected AstroidIndexError for unknown mapping")
""",
}


@contextmanager
def sandbox(case: str, image: str, patch: bytes = b""):
    commit, prefix, _ = CASES[case]
    env = DockerEnvironment(
        image=image,
        cwd="/testbed",
        interpreter=["bash", "-c"],
        env={
            "PATH": "/opt/miniconda3/envs/testbed/bin:/usr/local/bin:/usr/bin:/bin",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PAGER": "cat",
        },
        run_args=[
            "--pull=never",
            "--rm",
            "--network=none",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--memory=3g",
            "--cpus=2",
            "--pids-limit=256",
        ],
    )
    try:
        checked(env, f"git checkout --quiet --detach {commit}")
        if checked(env, "git rev-parse HEAD") != commit or checked(env, "git status --porcelain"):
            raise RuntimeError("Unclean or incorrect dev base")
        if patch:
            subprocess.run(
                ["docker", "exec", "-i", "-w", "/testbed", env.container_id, "git", "apply", "--index", "-"],
                input=patch,
                check=True,
                capture_output=True,
                timeout=15,
            )
            diff = checked(env, "git diff --cached --no-renames --raw --no-abbrev")
            for line in diff.splitlines() or [""]:
                match = re.fullmatch(r":(100644|100755) \1 [a-f0-9]+ [a-f0-9]+ M\t([\w./-]+\.py)", line)
                if (
                    not match
                    or not match[2].startswith(prefix)
                    or re.search(r"/(tests?/|test_|conftest\.)|_test\.py$", match[2])
                ):
                    raise ValueError("Expected only modifications to existing package source")
                checked(env, f"python -m py_compile {shlex.quote(match[2])}")
            # The original submission command uses git diff against the index.
            checked(env, "git restore --staged -- .")
        yield env
    finally:
        subprocess.run(["docker", "rm", "-f", env.container_id], check=True, capture_output=True, timeout=20)
        env.container_id = None


def visible(case: str, image: str, out: Path, stage: str, patch: bytes = b"", *, probe: bool = True) -> dict:
    folder = out / stage
    folder.mkdir()
    if patch:
        (folder / "candidate.patch").write_bytes(patch)
    with sandbox(case, image, patch) as env:

        def example() -> str:
            if not probe:
                raise TimeoutError("offline control")
            if case == "pylint-dev__astroid-1333" and (ROOT / "probe-deps").is_dir():
                subprocess.run(
                    ["docker", "cp", str(ROOT / "probe-deps"), env.container_id + ":/tmp/probe"],
                    check=True,
                    timeout=20,
                    capture_output=True,
                )
                checked(env, "python -m pip install --no-index --disable-pip-version-check --no-deps /tmp/probe/*.whl")
            result = env.execute({"command": shlex.join(["python", "-c", EXAMPLES[case]])}, timeout=15)
            (folder / "public.log").write_text(result["output"], encoding="utf-8")
            if result["returncode"] == 0:
                return "passed"
            if result["returncode"] == 1 and re.search(
                r"(?m)^(AssertionError|AttributeError|.*InferenceError|AstroidIndexError):?", result["output"]
            ):
                return "failed"
            raise RuntimeError("public example inconclusive")

        observation = optional_probe(example)
        save(folder, "probe.json", observation)
        targets = shlex.join(shlex.split(CASES[case][2]))
        command = f"python -m pytest -q -o addopts= --tb=short --junitxml=/tmp/results.xml {targets}"
        result = env.execute({"command": command}, timeout=65)
        (folder / "pytest.log").write_text(result["output"], encoding="utf-8")
        if result["returncode"] not in (0, 1):
            raise RuntimeError("Repository tests unavailable")
        nodes = ElementTree.fromstring(checked(env, "cat /tmp/results.xml")).findall(".//testcase")
        observed = {}
        for node in nodes:
            name = node.attrib.get("classname", "") + "::" + node.attrib["name"]
            if name in observed or node.find("error") is not None or node.find("skipped") is not None:
                raise RuntimeError("Inconclusive repository test")
            observed[name] = "failed" if node.find("failure") is not None else "passed"
        if not observed or bool(result["returncode"]) != ("failed" in observed.values()):
            raise RuntimeError("Missing or inconsistent repository test evidence")
        observed["public:example"] = observation["status"]
        save(folder, "observed.json", observed)
        print(
            stage,
            len(nodes),
            "repository tests,",
            list(observed.values()).count("failed"),
            "failures including public,",
            observation["status"],
            flush=True,
        )
        return observed


def feedback(out: Path, failed: list[str], patch: bytes) -> str:
    logs = [
        (out / "draft" / name).read_text(encoding="utf-8")[-3500:]
        for name in ("pytest.log", "public.log")
        if (out / "draft" / name).exists()
    ]
    report = {"sha256": hashlib.sha256(patch).hexdigest(), "failed": failed, "logs": logs}
    save(out, "feedback.json", report)
    return (
        "\nA first draft is already applied. Below is evidence from the original repository tests and public issue. "
        "Identify the underlying cause and reconcile the issue with existing behavior. Do not suppress diagnostics "
        "or specialize on test inputs. Verify before submitting the full source diff against HEAD.\n"
        + json.dumps(report)
    )


def run_pair(case: str, image: str, out: Path, generate, *, probe: bool = True) -> dict:
    base = visible(case, image, out, "base", probe=probe)
    draft = generate(b"", "")
    if not draft.strip():
        raise ValueError("Empty draft")
    initial = visible(case, image, out, "draft", draft, probe=probe)
    failed = failures(base, initial)
    status, final = "no_confirmed_failure", draft
    if failed:
        status = "retained_draft"
        try:
            revised = generate(draft, feedback(out, failed, draft))
            if revised.strip() and revised != draft:
                after = visible(case, image, out, "revision", revised, probe=probe)
                if accept(base, initial, after):
                    status, final = "accepted_revision", revised
        except (ValueError, RuntimeError, subprocess.SubprocessError) as error:
            save(out, "revision-error.json", {"error_type": type(error).__name__})
    (out / "selected.patch").write_bytes(final)
    return {
        "status": status,
        "failures": failed,
        "draft_sha256": hashlib.sha256(draft).hexdigest(),
        "selected_sha256": hashlib.sha256(final).hexdigest(),
    }


def live(case: str, image: str, out: Path, issue: str) -> dict:
    from experiments.v7.model import BudgetModel

    config = yaml.safe_load((REPO / "src/minisweagent/config/benchmarks/swebench.yaml").read_text(encoding="utf-8"))
    deadline = time.monotonic() + 300
    model = BudgetModel(ROOT, out, deadline, config["model"])

    def generate(patch: bytes, note: str) -> bytes:
        model.phase = "revision" if patch else "draft"
        with sandbox(case, image, patch) as env:
            agent = DefaultAgent(
                model,
                env,
                **(
                    config["agent"]
                    | {
                        "step_limit": 30,
                        "cost_limit": 0.475,
                        "wall_time_limit_seconds": max(1, int(deadline - time.monotonic())),
                    }
                ),
            )
            result = agent.run(task=issue + note)
            print(model.phase, result.get("exit_status"), model.calls, flush=True)
            return result.get("submission", "").encode()

    try:
        return run_pair(case, image, out, generate)
    finally:
        save(out, "usage.json", {"calls": model.calls, "upper_usd": model.spent})


def main(name: str, paid: bool = False):
    logging.disable(logging.CRITICAL)
    if not re.fullmatch(r"[a-z0-9-]+", name):
        raise typer.BadParameter("Use a new run name")
    target = ROOT / "runs" / "v7" / name
    target.mkdir(parents=True, exist_ok=False)
    rows = json.loads((ROOT / "dev-public.json").read_text(encoding="utf-8"))
    if len(rows) != 23 or any(set(row) != {"repo", "instance_id", "base_commit", "problem_statement"} for row in rows):
        raise ValueError("Expected public dev fields only")
    if paid:
        # One approved two-case batch, never silently resume or repeat it.
        if name != "pair-02":
            raise ValueError("This pilot permits only the diagnosed transport recovery")
        (target.parent / "pair-02.lock").touch(exist_ok=False)
    for case in CASES:
        (row,) = [r for r in rows if r["instance_id"] == case and r["base_commit"] == CASES[case][0]]
        tag = "a7devfix/sweb.eval.x86_64." + case.replace("__", "_1776_") + ":v1-20261212"
        image = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", tag], text=True).strip()
        out = target / case
        out.mkdir()
        save(
            out,
            "manifest.json",
            {
                "instance_id": case,
                "image": image,
                "base_commit": row["base_commit"],
                "origin": "fresh_default_agent" if paid else "offline_control",
                "official_score": None,
            },
        )
        print(case, flush=True)
        if paid:
            try:
                report = live(case, image, out, row["problem_statement"])
            except Exception as error:
                report = {"status": "incomplete", "error_type": type(error).__name__}
        else:
            from experiments.v7.control import exercise

            report = exercise(case, image, out, run_pair, visible, sandbox)
        save(out, "result.json", report)
        print(report, flush=True)


if __name__ == "__main__":
    typer.run(main)
