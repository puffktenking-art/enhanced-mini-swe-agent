"""Collect paired visible-test evidence from two independent benchmark containers."""

import hashlib
import json
import re
import shlex
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import typer

from minisweagent.enhanced.issue import analyze, plan_reproduction
from minisweagent.enhanced.testing import compare, discover, execute, select, summarize_feedback
from minisweagent.enhanced.testing.issue_probe import compare_notes, execute_notes_probe, plan_notes_probe
from minisweagent.environments.docker import DockerEnvironment


def save(out: Path, name: str, data: dict) -> None:
    (out / name).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def checked(env: DockerEnvironment, command: str) -> str:
    result = env.execute({"command": command})
    if result["returncode"] != 0:
        raise RuntimeError(f"Task environment failed: {result['output']} {result.get('exception_info', '')}")
    return result["output"].strip()


def has_error(output: str, error: str | None) -> bool:
    return error is not None and any(line.strip().removeprefix("E ").lstrip() == error for line in output.splitlines())


def repro_status(result: dict, error: str | None) -> str:
    if result.get("exception_info") or result["returncode"] < 0:
        return "execution_error"
    if result["returncode"] == 0:
        return "completed"
    lines = result["output"].strip().splitlines()
    return "reported_error" if lines and lines[-1].strip() == error else "other_failure"


@contextmanager
def environment(image: str, commit: str, platform: str):
    env = DockerEnvironment(
        image=image,
        cwd="/testbed",
        interpreter=["bash", "-c"],
        run_args=[
            "--rm",
            f"--platform={platform}",
            "--network=none",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--memory=3g",
            "--cpus=2",
            "--pids-limit=256",
        ],
    )
    try:
        checked(env, f"git -c advice.detachedHead=false checkout --quiet --detach {commit}")
        if checked(env, "git rev-parse HEAD") != commit or checked(env, "git status --porcelain"):
            raise RuntimeError("Image must provide a clean working tree at the requested commit")
        yield env
    finally:
        subprocess.run([env.config.executable, "rm", "-f", env.container_id], check=True, capture_output=True)
        env.container_id = None


def apply_patch(env: DockerEnvironment, patch: bytes) -> None:
    subprocess.run(
        [env.config.executable, "exec", "-i", "-w", "/testbed", env.container_id, "git", "apply", "-"],
        input=patch,
        check=True,
        timeout=60,
    )


def main(
    issue_file: Path,
    patch: Path,
    out: Path,
    image: str = typer.Option(...),
    base_commit: str = typer.Option(...),
    python: str = "/opt/miniconda3/envs/testbed/bin/python",
    platform: str = "linux/amd64",
    max_tests: int = typer.Option(5, min=0),
    seconds: int = typer.Option(90, min=1),
    issue_probe: bool = typer.Option(False, "--issue-probe", help="Check supported public issue diagnostics."),
    graph: Path | None = None,
    history: Path | None = None,
    ranked: bool = True,
    python_repro_block: int | None = typer.Option(
        None, min=0, help="Run this zero-based, explicitly labeled Python snippet from the public issue."
    ),
    repro_error: str | None = typer.Option(None, help="Exact reported exception line from the public issue."),
    repro_assertions: Path | None = typer.Option(
        None, help="Reviewed Python assertions for an explicit expected result, appended to the selected snippet."
    ),
):
    if not re.fullmatch("[0-9a-f]{40}", base_commit):
        raise typer.BadParameter("Use the full original commit SHA")
    patch_bytes = patch.read_bytes()
    if not patch_bytes.strip():
        raise typer.BadParameter("Need a nonempty candidate diff for paired visible tests")
    patch_text = patch_bytes.decode("utf-8")
    digest = hashlib.sha256(patch_bytes).hexdigest()
    issue = analyze(issue_file.read_text(encoding="utf-8"))
    if issue_probe and python_repro_block is not None:
        raise typer.BadParameter("Select either --issue-probe or --python-repro-block")
    notes_probe = plan_notes_probe(issue) if issue_probe and max_tests else None
    reproduction = plan_reproduction(issue)
    snippets = [s for s in reproduction.scripts if s.language.lower() in {"py", "python", "python3"}]
    if python_repro_block is not None and python_repro_block >= len(snippets):
        raise typer.BadParameter(f"The issue contains only {len(snippets)} explicitly labeled Python snippets")
    if repro_assertions is not None and python_repro_block is None:
        raise typer.BadParameter("Assertions require --python-repro-block")
    assertion_text = repro_assertions.read_text(encoding="utf-8") if repro_assertions else ""
    if repro_assertions is not None and not assertion_text.strip():
        raise typer.BadParameter("Provide a nonempty reviewed assertions file")
    if repro_error is not None:
        repro_error = repro_error.strip()
        if not repro_error or not has_error(issue.raw_issue, repro_error):
            raise typer.BadParameter("Use an exact exception line from the public issue")
    out.mkdir(parents=True, exist_ok=False)
    save(out, "issue.json", issue.model_dump(mode="json"))
    save(out, "reproduction-plan.json", reproduction.model_dump(mode="json"))
    results = []
    repro_results = {}
    notes_results = {}
    after_assertions_passed = None
    first_feedback = None
    manifest = {
        "base_commit": base_commit,
        "candidate_sha256": digest,
        "image": image,
        "ranked": ranked,
        "max_tests": max_tests,
        "seconds_per_revision": seconds,
        "python": python,
        "platform": platform,
        "issue_sha256": hashlib.sha256(issue_file.read_bytes()).hexdigest(),
        "python_repro_block": python_repro_block,
        "issue_probe": issue_probe,
        "issue_probe_eligible": notes_probe is not None,
        "repro_error": repro_error,
        "repro_assertions_sha256": hashlib.sha256(assertion_text.encode()).hexdigest() if assertion_text else None,
    }
    save(out, "manifest.json", manifest)
    for stage in ("before", "after"):
        revision = base_commit if stage == "before" else f"{base_commit}+{digest[:12]}"
        probe_seconds = 0.0
        if python_repro_block is not None:
            snippet = snippets[python_repro_block]
            marker = f"A7_ASSERTIONS_PASSED_{uuid4().hex}"
            code = snippet.code
            if assertion_text:
                code += f"\n{assertion_text}\nprint({marker!r})"
            with environment(image, base_commit, platform) as env:
                if stage == "after":
                    apply_patch(env, patch_bytes)
                started = time.monotonic()
                execution = env.execute({"command": shlex.join([python, "-c", code])}, timeout=min(30, seconds))
                probe_seconds = time.monotonic() - started
            status = repro_status(execution, repro_error)
            repro_results[stage] = status
            assertions_passed = (
                status == "completed" and marker in execution["output"].splitlines() if assertion_text else None
            )
            if stage == "after":
                after_assertions_passed = assertions_passed
            save(
                out,
                stage + "-repro.json",
                {
                    "revision": revision,
                    "line": snippet.start_line,
                    "seconds": probe_seconds,
                    "status": status,
                    "assertions_passed": assertions_passed,
                    **execution,
                },
            )
            if stage == "before" and status == "reported_error":
                first_feedback = {"source": "issue_snippet", "seconds": probe_seconds}
        with environment(image, base_commit, platform) as env:
            if stage == "after":
                apply_patch(env, patch_bytes)
            started = time.monotonic()
            if notes_probe:
                notes_results[stage] = execute_notes_probe(notes_probe, env, python, min(15, seconds))
                save(out, stage + "-issue-probe.json", {"revision": revision, **notes_results[stage]})
            if stage == "before":
                available = max_tests - int(notes_probe is not None)
                remaining = max(0.0, seconds - probe_seconds - (time.monotonic() - started))
                discovery = (
                    discover(env, python=python, timeout=remaining)
                    if available and remaining > 0
                    else {"status": "ok", "candidates": []}
                )
                save(out, "discovery.json", discovery)
                plan = select(
                    issue.model_dump(),
                    json.loads(graph.read_text()) if graph else {},
                    patch_text,
                    json.loads(history.read_text()) if history else {},
                    {
                        "candidates": discovery if discovery["status"] in {"ok", "fallback"} else [],
                        "max_tests": available,
                        "max_seconds": seconds,
                        "python": python,
                        "ranked": ranked,
                        "stop_after_failed_tier": False,
                        "evidence_dir": str(out / "logs"),
                    },
                )
                save(out, "test-plan.json", plan)
            elapsed = probe_seconds + time.monotonic() - started
            observed = execute(plan | {"max_seconds": max(0.0, seconds - elapsed)}, env, revision)
            save(out, stage + ".json", observed)
            results.append(observed)
            if stage == "before" and first_feedback is None and repro_error:
                for test_id, item in observed["tests"].items():
                    elapsed += item["duration"]
                    if item["status"] in {"failed", "error"} and has_error(
                        Path(item["log"]).read_text(encoding="utf-8"), repro_error
                    ):
                        first_feedback = {"source": test_id, "seconds": elapsed}
                        break
    report = compare(*results)
    report["first_reported_error"] = first_feedback
    if repro_results:
        report["issue_reproduction"] = repro_results | {
            "baseline_reproduced": repro_results["before"] == "reported_error" if repro_error else None,
            "after_no_crash": repro_results["after"] == "completed",
            "after_assertions_passed": after_assertions_passed,
        }
    if notes_probe:
        report["issue_reproduction"] = compare_notes(notes_probe, notes_results["before"], notes_results["after"])
    elif issue_probe:
        report["issue_reproduction"] = {
            "status": "not_run",
            "reason": (
                "No test budget" if not max_tests else "The public issue lacks enough evidence for a supported probe"
            ),
        }
    save(out, "comparison.json", report)
    save(
        out,
        "feedback.json",
        summarize_feedback(
            *results,
            issue_reproduction=report.get("issue_reproduction"),
            reported_error=repro_error,
        ) | {"candidate_patch_sha256": digest},
    )
    typer.echo(json.dumps(report["counts"]))


if __name__ == "__main__":
    typer.run(main)
