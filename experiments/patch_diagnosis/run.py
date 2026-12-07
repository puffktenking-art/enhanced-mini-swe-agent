"""Fixed, paired development ablations and a reproducible offline rollback demonstration."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import asdict
from pathlib import Path

import typer
from metrics import summarize

from minisweagent.enhanced.adapters import Budget
from minisweagent.enhanced.contracts import Diagnosis, IssueContext, PatchCandidate, RepoContext, Snippet, TestResult
from minisweagent.enhanced.diagnosis.log_parser import parse
from minisweagent.enhanced.events import EventLog
from minisweagent.enhanced.orchestrator import PatchStages
from minisweagent.enhanced.patch.generator import PatchService, unified
from minisweagent.enhanced.patch.planner import PatchConfig, retrieval_feedback
from minisweagent.enhanced.patch.validator import PatchPolicy, git
from minisweagent.enhanced.versioning.manager import VersionManager
from minisweagent.exceptions import FormatError
from minisweagent.models import get_model

HERE = Path(__file__).resolve().parent
IMAGE = "swebench/sweb.eval.x86_64.sqlfluff_1776_sqlfluff-1625:latest"
MODEL = "ollama_chat/llama3:8b"
MODES = {"full": PatchConfig(), "no_patch_plan": PatchConfig(patch_plan=False),
         "raw_log": PatchConfig(structured_diagnosis=False)}
app = typer.Typer(add_completion=False)


@app.callback()
def main():
    """Patch and diagnosis experiments."""


def save(path: Path, obj) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def source(case: dict, key: str) -> str:
    return f"def {case['symbol']}(x):\n    {case[key]}\n\n\ndef identity(value):\n    return value\n"


def new_repo(directory: Path, text: str) -> Path:
    directory.mkdir()
    git(directory, "init", "-q")
    git(directory, "config", "core.autocrlf", "false")
    (directory / "subject.py").write_bytes(text.encode())
    git(directory, "add", "--", "subject.py")
    env = dict(os.environ, GIT_AUTHOR_DATE="2026-01-01T00:00:00+00:00", GIT_COMMITTER_DATE="2026-01-01T00:00:00+00:00")
    git(directory, "-c", "user.name=A7 fixture", "-c", "user.email=fixture@localhost", "commit", "-qm", "task base", env=env)
    return directory


def context(case: dict, revision: str, text: str) -> RepoContext:
    return RepoContext(revision, [Snippet("subject.py", case["symbol"], 1, 2, text.partition("\n\n")[0] + "\n"),
                                  Snippet("subject.py", "identity", 5, 6, "def identity(value):\n    return value\n")])


def probe(case: dict, revision: str, text: str, tests: list, image: str, before=None) -> TestResult:
    payload = json.dumps({"symbol": case["symbol"], "source": text, "tests": tests})
    command = ["docker", "run", "--rm", "-i", "--network", "none", "--read-only", "--cap-drop=ALL",
               "--security-opt=no-new-privileges", "--user", "65534:65534", "--pids-limit", "48", "--cpus", "1",
               "--memory", "384m", "--tmpfs", "/tmp:rw,nosuid,size=32m", "--entrypoint",
               "/opt/miniconda3/envs/testbed/bin/python", image, "-I", "-B", "-c", (HERE / "probe.py").read_text()]
    start = time.monotonic()
    p = subprocess.run(command, input=payload.encode(), capture_output=True, timeout=45)
    out = p.stdout.decode("utf-8", "replace")
    head, marker, tail = out.rpartition("A7_RESULT ")
    if not marker or p.returncode not in (0, 1):
        raise RuntimeError((out + p.stderr.decode("utf-8", "replace"))[-3000:])
    return TestResult(revision, json.loads(tail), before or {}, head, time.monotonic() - start, returncode=p.returncode)


def local_model():
    # The text model uses the original framework's communication and usage accounting.
    return get_model(MODEL, {"model_class": "litellm_textbased", "action_regex": r"^\s*(.*?)\s*$",
                             "cost_tracking": "ignore_errors", "model_kwargs": {
                                 "api_base": "http://127.0.0.1:11434", "temperature": 0, "seed": 7,
                                 "max_tokens": 384, "timeout": 180, "num_retries": 0,
                                 "response_format": {"type": "json_object"}}})


def seed(case, temp: Path, events):
    original, draft = source(case, "base"), source(case, "draft")
    repo = new_repo(temp / "source", original)
    versions = VersionManager(str(repo), parent=str(temp), policy=PatchPolicy(allowed=("subject.py",)), events=events)
    candidate = PatchCandidate.create(versions.base_revision, unified("subject.py", original, draft),
                                      reason="Fixed first attempt supplied equally to each arm.")
    return versions, candidate, versions.apply(candidate)


@app.command()
def demo(output: Path):
    """Replay the empty-list example with a scripted model, real Git and real visible tests."""
    from minisweagent.models.test_models import DeterministicModel, make_output

    case = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))[0]
    output.mkdir(parents=True)
    events = EventLog(output)
    issue = IssueContext(case["issue"])
    plan = {"target_symbols": ["normalize"], "steps": ["change the return expression"],
            "expected_effect": "preserve empty lists", "risk": "None is also falsy"}
    answers = [{"plan": plan, "reason": reason, "edits": [{"path": "subject.py", "old": old, "new": new}]}
               for old, new, reason in [(case["base"], case["draft"], "Return an empty list for falsy input."),
                                         (case["draft"], "return x", "The failing None assertion requires preserving both inputs.")]]
    model = DeterministicModel(outputs=[make_output(json.dumps(a), [], 0) for a in answers], cost_per_call=0)
    budget = Budget(2)
    with tempfile.TemporaryDirectory() as tmp:
        repo = new_repo(Path(tmp) / "source", source(case, "base"))
        versions = VersionManager(str(repo), parent=tmp, events=events, policy=PatchPolicy(allowed=("subject.py",)))
        service = PatchService(versions, model)
        hooks = PatchStages(service, budget)

        def run_visible(revision, before=None):
            # Only the two built-in scripted responses are reachable from this offline demo.
            code = ("import sys; sys.path.insert(0, '.'); import subject\n"
                    "values = [('empty', [], []), ('missing', None, None), ('values', [3], [3])]\n"
                    "for name, value, expected in values:\n"
                    " actual = subject.normalize(value)\n"
                    " print(('PASSED' if actual == expected else 'FAILED') + ' test_behavior.py::test_' + name"
                    " + ('' if actual == expected else f' - AssertionError: expected {expected!r}, got {actual!r}'))\n")
            run = subprocess.run([sys.executable, "-I", "-B", "-c", code], cwd=versions.cwd, check=True,
                                 capture_output=True, text=True)
            statuses = {line.split()[1]: line.split()[0] for line in run.stdout.splitlines()}
            return TestResult(revision, statuses, before or {}, run.stdout, returncode=int("FAILED" in statuses.values()))

        base = versions.base_revision
        base_result = run_visible(base)
        first, p1 = hooks.patch(issue, context(case, base, source(case, "base")), None, [])
        p1_result = run_visible(p1.revision, base_result.statuses)
        ctx1 = context(case, p1.revision, source(case, "draft"))
        diagnosis = hooks.diagnose(p1_result, ctx1, first.diff, [])
        events.record("mock_retrieval", query_spec=retrieval_feedback(diagnosis))
        second = service.refine(issue, ctx1, first, diagnosis, budget)
        p2 = versions.apply(second)
        p2_result = run_visible(p2.revision, base_result.statuses)
        hooks.rollback(p1.snapshot_id)
        restored = run_visible(p1.revision, base_result.statuses)
        versions.restore(p2.snapshot_id)
        final = run_visible(p2.revision, base_result.statuses)
        assert diagnosis.regressed_tests == ["test_behavior.py::test_missing"]
        assert restored.statuses == p1_result.statuses and p2_result.statuses == final.statuses and final.returncode == 0
        patch = hooks.finalize(p2.snapshot_id)
        (output / "final.patch").write_bytes(patch.encode())
        save(output / "demo.json", {"model": "scripted", "calls": budget.calls, "task": issue.raw_issue,
             "diagnosis": asdict(diagnosis), "versions": {"base": base, "p1": asdict(p1), "p2": asdict(p2)},
             "visible_tests": {label: r.statuses for label, r in [("base", base_result), ("P1", p1_result),
                                ("P2", p2_result), ("restored_P1", restored), ("restored_P2", final)]}})
        print("P1 regression:", diagnosis.regressed_tests[0])
        print("Restored P1 reproduces the failure. Restored P2 passes all three visible tests.")


def run_arm(case: dict, mode: str, output: Path, model, image: str) -> dict:
    output.mkdir(parents=True)
    started = time.monotonic()
    events = EventLog(output / "trace")
    with tempfile.TemporaryDirectory() as tmp:
        versions, first, p1 = seed(case, Path(tmp), events)
        issue = IssueContext(case["issue"])
        ctx = context(case, p1.revision, source(case, "draft"))
        baseline = probe(case, versions.base_revision, source(case, "base"), case["visible"], image)
        visible = probe(case, p1.revision, source(case, "draft"), case["visible"], image, baseline.statuses)
        service = PatchService(versions, model, MODES[mode])
        feedback = service.observe(visible, ctx, first.diff, [])
        query = retrieval_feedback(feedback)
        budget = Budget(1)
        success, error, p2, repeated = False, "", p1, False
        try:
            candidate = service.refine(issue, ctx, first, feedback, budget)
            p2 = versions.apply(candidate)
            repeated = p2.diff_hash == p1.diff_hash
        except (ValueError, KeyError, TypeError, FormatError) as exc:
            error = str(exc)
            # A no-change proposal repeats the existing candidate. Other invalid proposals are separate.
            repeated = error in {"Candidate makes no change", "Changed file count outside limits: 0"}
        final_source = versions.read(p2.revision, "subject.py")
        after = probe(case, p2.revision, final_source, case["visible"], image, baseline.statuses)
        holdout = json.loads((HERE / "holdout.json").read_text())[case["id"]]
        held = probe(case, p2.revision, final_source, holdout, image)
        if not error:
            success = after.returncode == held.returncode == 0
        diff = versions.export(versions.base_revision, p2.snapshot_id)
        (output / "prediction.patch").write_bytes(diff.encode())
        for stage, result in (("baseline", baseline), ("draft", visible), ("after", after), ("holdout", held)):
            save(output / (stage + ".json"), asdict(result))
        # A restore of P1 and a second restore of P2 verify sibling-independent, cumulative export.
        versions.restore(p1.snapshot_id)
        assert versions.read(p1.revision, "subject.py") == source(case, "draft")
        versions.restore(p2.snapshot_id)
        assert versions.export(versions.base_revision, p2.snapshot_id) == diff
        rows = [json.loads(x) for x in (events.directory / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        usage = next(x for x in rows if x["event"] == "model_call")
        if isinstance(feedback, Diagnosis):
            ranked = query.get("symbols", [])
        else:
            ranked = [loc.symbol for loc in reversed(parse(visible).locations) if loc.path.rsplit("/", 1)[-1] == "subject.py"]
        hit = bool(ranked and ranked[0] == case["symbol"])
        row = {"task": case["id"], "mode": mode, "applied": p2.snapshot_id != p1.snapshot_id,
               "next_round_effective": after.returncode == 0, "resolved_dev": success, "repeated_patch": repeated,
               "localization_hit_at_1": hit, "error": error, "base": versions.base_revision, "first": p1.revision,
               "final": p2.revision, "model_call": usage, "visible": after.statuses, "holdout": held.statuses,
               "regressed_tests": [k for k,v in after.statuses.items() if v == "FAILED" and baseline.statuses[k] == "PASSED"],
               "fail_to_pass": sum(v == "FAILED" and after.statuses[k] == "PASSED" for k, v in baseline.statuses.items()),
               "baseline_fail": list(baseline.statuses.values()).count("FAILED"),
               "pass_to_pass": sum(v == "PASSED" and after.statuses[k] == "PASSED" for k, v in baseline.statuses.items()),
               "baseline_pass": list(baseline.statuses.values()).count("PASSED"), "wall_seconds": time.monotonic() - started,
               "version_service_calls": sum(e["event"] == "version_call" for e in rows),
               "test_seconds": sum(x.elapsed for x in (baseline, visible, after, held))}
        save(output / "result.json", row)
        return row


@app.command()
def ablate(output: Path):
    """Compare three configurations on eight constructed tasks with one real local LLM call per arm."""
    os.environ.setdefault("MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT", "1")
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    cases = json.loads((HERE / "cases.json").read_text())
    output.mkdir(parents=True, exist_ok=True)
    digest = subprocess.check_output(["docker", "image", "inspect", IMAGE, "--format", "{{.Id}}"], text=True).strip()
    with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=5) as resp:
        model_digest = next(m["digest"] for m in json.load(resp)["models"] if m["name"] == "llama3:8b")
    manifest = {"suite": "constructed development", "model": MODEL, "model_digest": model_digest, "image": IMAGE,
                "image_digest": digest, "seed": 7, "temperature": 0, "max_calls": 1, "max_output_tokens": 384,
                "cases": [c["id"] for c in cases], "modes": list(MODES),
                "files": {f: hashlib.sha256((HERE / f).read_bytes()).hexdigest() for f in ("cases.json", "holdout.json", "probe.py")},
                "python": sys.version.split()[0]}
    import minisweagent.enhanced
    code_dir = Path(minisweagent.enhanced.__file__).parent
    manifest["code_sha256"] = {f.relative_to(code_dir.parent.parent.parent).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()
                               for f in sorted(code_dir.rglob("*.py"))}
    manifest["files"].update({f: hashlib.sha256((HERE / f).read_bytes()).hexdigest() for f in ("run.py", "metrics.py")})
    if (output / "manifest.json").exists() and json.loads((output / "manifest.json").read_text()) != manifest:
        raise ValueError("Existing run has a different frozen manifest")
    save(output / "manifest.json", manifest)
    model = local_model()
    rows = []
    for i, case in enumerate(cases):
        modes = list(MODES)
        for mode in modes[i % len(modes):] + modes[:i % len(modes)]:
            dest = output / case["id"] / mode
            if (dest / "result.json").exists():
                row = json.loads((dest / "result.json").read_text(encoding="utf-8"))
            else:
                attempt = dest if not dest.exists() else dest / ("retry-" + str(time.time_ns()))
                row = run_arm(case, mode, attempt, model, digest)
                if attempt != dest:
                    save(dest / "result.json", row | {"attempt_directory": attempt.name})
            rows.append(row)
            print(case["id"], mode, row["resolved_dev"], row["error"][:120], flush=True)
    save(output / "summary.json", summarize(rows, MODES))


if __name__ == "__main__":
    app()
