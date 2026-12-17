"""Generate a frozen patch from public inputs. Scoring belongs to a separate process."""

import argparse
import hashlib
import logging
import re
import subprocess
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

from b42_sources import extract, read, sha, write
from b_budget import MODEL, USD, Ledger, PaidClient, ProviderError
from b_mini import MeteredMini
from b_probes import FrozenVerifier
from b_runtime import image_for, public_task, workspace

from minisweagent.agents.default import DefaultAgent
from minisweagent.config import get_config_from_spec
from minisweagent.enhanced.guidance import COMBINED, GUARDED, LINKED, TRACE, GuidedAgent, guidance
from minisweagent.enhanced.repair.adaptive import (
    ADAPTIVE_TRACE,
    GUIDE,
    AdaptiveOnlyAgent,
    AdaptiveWithoutFeedback,
    regression_hint,
)
from minisweagent.enhanced.repair.progress import CHECK_GUIDE, ProgressMixin
from minisweagent.enhanced.repair.trace_v2 import PLAN, TRACE_V2, TraceV2Agent
from minisweagent.enhanced.repository.retrieval import RepositoryIndex
from minisweagent.enhanced.repository.shared_context import local_encoding
from minisweagent.enhanced.repository.v4.catalog import catalog
from minisweagent.enhanced.repository.v4.navigation import LIGHT
from minisweagent.enhanced.repository.v4.policy import ADAPTIVE, DYNAMIC
from minisweagent.enhanced.review_agent import ReviewedAgent
from minisweagent.models.test_models import DeterministicModel, make_output
from minisweagent.run.benchmarks.swebench import DEFAULT_CONFIG_FILE

ABLATIONS = {"E0": None, "E1": "V1", "E2": LIGHT, "E3": ADAPTIVE, "E4": DYNAMIC}
TRACE_RESET = "B-Trace-Adaptive-V2-Reset"
TEAM = {
    **ABLATIONS,
    "C": None,
    "BC-Light": LIGHT,
    "BC-Loop": LINKED,
    "BC-Trace": TRACE,
    "BC-Paired": TRACE,
    "BC-Flow": TRACE,
    "BC-Recheck": TRACE,
    "BC-Compact": TRACE,
    "BC-Guard": TRACE,
    "BC-Current": TRACE,
    "BC-Preview": TRACE,
    "BC-Context-Preview": TRACE,
    "ABC-Check": TRACE,
    "ABC-Guide": TRACE,
    "ABC-Check-Preview": TRACE,
    "ABC-Guide-Preview": TRACE,
}
MODES = {
    **TEAM,
    "mini": None,
    "SWE-agent": None,
    "B-Full": "V1",
    "B-Light": LIGHT,
    "B-Confidence": ADAPTIVE,
    "B-Dynamic": DYNAMIC,
    "B-V4": COMBINED,
    "B-Guarded": GUARDED,
    "B-Links": LINKED,
    "B-V8": LINKED,
    "B-Loop": LINKED,
    "B-Trace": TRACE,
    "B-Trace-NoFeedback": TRACE,
    ADAPTIVE_TRACE: TRACE,
    "B-Trace-Adaptive-NoFeedback": TRACE,
    "mini-Adaptive": None,
    "mini-Adaptive-NoFeedback": None,
    TRACE_V2: TRACE,
    TRACE_RESET: TRACE,
    "B-V8R": LINKED,
    "B-V7": GUARDED,
    "B-Fixed": GUARDED,
}
STEP_LIMIT = 40
TIME_LIMIT = 600
ARM_LIMIT = 300_000_000


def limits_for(arm: str) -> tuple[int, int]:
    return (250, 600_000_000) if arm in ABLATIONS else (STEP_LIMIT, ARM_LIMIT)


class ProgressAgent(ProgressMixin, GuidedAgent):
    """Detect stalls without introducing a separate reviewer call."""


class ProgressReview(ProgressMixin, ReviewedAgent):
    """Source-aware review and a bounded stall guard."""


def hints_for(data: Path, task: dict, variant: str, workspace_root: Path, *, include_tests: bool = False):
    revision = task["base_commit"]
    manifest = next(t for t in read(data / "tasks.json") if t["instance_id"] == task["instance_id"])
    if any(manifest[k] != v for k, v in task.items()):
        raise ValueError("Changed public input")
    archive = data / "archives" / f"{revision}.tar.gz"
    if sha(archive) != manifest["sha256"]:
        raise ValueError("Source snapshot changed")
    with tempfile.TemporaryDirectory(dir=workspace_root) as tmp:
        root = Path(tmp)
        extract(archive, revision, root)
        index = RepositoryIndex.create(root, revision)
        hints = guidance(index, task["problem_statement"], variant)
        if include_tests:
            hints.tests = catalog(index, task["problem_statement"], hints.ranked, hints.links)
        return hints


def smoke_model(*, preview: bool = False):
    commands = [
        "pwd; git rev-parse HEAD; git status --porcelain",
        "printf '%s\\n' '# isolated smoke' > b_smoke.py; git add b_smoke.py; git diff --binary HEAD > patch.txt",
        "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt",
    ]
    if preview:
        commands[1] = commands[1].partition("; git diff")[0]
        commands[2] = "C_SUBMIT 1"
    return DeterministicModel(outputs=[make_output("", [{"command": c}], 0) for c in commands])


def agent_for(stack, env, model, task, config, data, dest, arm, pin):
    steps, budget = limits_for(arm)
    options = config["agent"] | {
        "step_limit": steps,
        "wall_time_limit_seconds": TIME_LIMIT,
        "cost_limit": budget / USD,
        "output_path": dest / "trajectory.json",
    }
    variant = MODES[arm]
    if arm == "SWE-agent":
        from b_swe import Upstream

        return Upstream(
            stack, env, model, task, dest, data.parents[1] / "wheels" / "swe-tools", STEP_LIMIT, TIME_LIMIT, ARM_LIMIT
        )
    if arm in ("mini-Adaptive", "mini-Adaptive-NoFeedback"):
        options["system_template"] += "\n" + GUIDE
        agent = AdaptiveOnlyAgent(model, env, **options)
        agent.progress_feedback = False
        return agent
    if variant is None and arm not in TEAM:
        return DefaultAgent(model, env, **options)
    adaptive = arm in (ADAPTIVE_TRACE, "B-Trace-Adaptive-NoFeedback", TRACE_V2, TRACE_RESET)
    include_tests = arm.startswith("ABC-") or adaptive
    hints = hints_for(data, task, variant, dest, include_tests=include_tests) if variant else None
    if adaptive and (tip := regression_hint(hints)):
        hints.text += tip
        hints.tokens = len(local_encoding().encode_ordinary(hints.text))
    if hints:
        (dest / "hints.txt").write_bytes(hints.text.encode())
    if variant == TRACE:
        options["system_template"] += "\n" + CHECK_GUIDE
    if arm in TEAM:
        from b_bc import build_c

        return build_c(stack, env, model, task, pin, dest, arm, hints, options)
    if arm in (TRACE_V2, TRACE_RESET):
        from b_trace_checks import capture, check

        from minisweagent.enhanced.repair.trace_reset import ResetAgent

        options["system_template"] += "\n" + PLAN
        agent_type = ResetAgent if arm == TRACE_RESET else TraceV2Agent
        return agent_type(model, env, hints=hints, capture=capture, check=check, **options)
    if arm in (ADAPTIVE_TRACE, "B-Trace-Adaptive-NoFeedback"):
        options["system_template"] += "\n" + GUIDE
        return AdaptiveWithoutFeedback(model, env, hints=hints, **options)
    if arm == "B-Trace-NoFeedback":
        return ProgressAgent(model, env, hints=hints, progress_guard=False, **options)
    if arm in {"B-Loop", "B-Trace"}:
        return ProgressAgent(model, env, hints=hints, **options)
    if arm in {"B-V7", "B-Fixed", "B-V8", "B-V8R"}:
        if arm in {"B-V8", "B-V8R"}:
            from b_challenge import CandidateVerifier

            verifier = CandidateVerifier(task, pin, hints, model.client if isinstance(model, MeteredMini) else None)
        else:
            verifier = FrozenVerifier(data, task, pin, {hit.path for hit in hints.ranked.hits[: hints.shown]})
        if isinstance(model, MeteredMini) and arm not in {"B-V8", "B-V8R"}:
            usage = verifier.plan["usage"]
            model.client.run_limit -= round((usage["charged_usd"] + usage["held_usd"]) * USD)
            model.client.call_limit -= usage["requests"].get("charged", 0)
        agent_class = ProgressReview if arm == "B-V8R" else ReviewedAgent
        return agent_class(
            model,
            env,
            hints=hints,
            judge=verifier,
            controller=verifier.controller,
            fixed=arm == "B-Fixed",
            max_revisions=int(isinstance(model, MeteredMini)),
            **options,
        )
    return GuidedAgent(model, env, hints=hints, **options)


def run(home: Path, key: str, arm: str, group: str, key_file: Path | None, *, split: str = "dev"):
    if not re.fullmatch("[A-Za-z0-9_-]+", group) or arm not in MODES:
        raise ValueError("Bad group or arm")
    steps, budget = limits_for(arm)
    version_file = Path(__file__).resolve().parents[2] / "team.json"
    if arm in TEAM and (not version_file.is_file() or not read(version_file).get("c")):
        raise ValueError("Build a pinned C stage with stage_team.py first")
    if arm in TEAM and arm.startswith("ABC-") != bool(read(version_file).get("a")):
        raise ValueError("Only the ABC arms require a pinned A stage")
    if arm.endswith("-Preview"):
        from minisweagent.enhanced.patch.mini_agent import FeedbackOptions

        if not hasattr(FeedbackOptions, "preview"):
            raise ValueError("This C revision cannot issue numbered previews")
    if key_file and (version_file.parent / "local-draft.txt").exists():
        raise ValueError("Paid runs require committed sources")
    if arm in ABLATIONS and split != "dev":
        raise ValueError("The ablations use the original development protocol only")
    data = home / "bench" / split
    task = public_task(data, key)
    if not re.fullmatch(r"[\w.-]+__[\w.-]+-\d+", key):
        raise ValueError("Invalid instance id")
    mode = "paid" if key_file else "smoke"
    ident = f"{group}/{key}/{arm}"
    dest = home / "runs" / mode / ident
    if (dest / "result.json").exists():
        result = read(dest / "result.json")
        if (
            sha(dest / "prediction.patch") != result["patch_sha256"]
            or result["revision"] != task["base_commit"]
            or result["issue_sha256"] != hashlib.sha256(task["problem_statement"].encode()).hexdigest()
        ):
            raise ValueError("Frozen result changed")
        print(ident, "already complete", flush=True)
        return result
    ledger = Ledger(home / "accounting") if key_file else None
    client = PaidClient(ledger, key_file, ident, budget, call_limit=steps) if key_file else None
    if client:
        client.ensure_ready()
    dest.mkdir(exist_ok=False, parents=True)
    pin = image_for(task, fixed=split == "dev")
    if split != "dev":
        original = next(t for t in read(data / "tasks.json") if t["instance_id"] == key)
        if original.get("image_id") != pin["digest"]:
            raise ValueError("Changed frozen image")
    config = get_config_from_spec(DEFAULT_CONFIG_FILE)
    versions = (
        read(version_file)
        if version_file.exists()
        else {
            "b": subprocess.check_output(
                ["git", "-C", str(Path(__file__).resolve().parents[2]), "rev-parse", "HEAD"], text=True
            ).strip()
        }
    )
    meta = {
        "instance_id": key,
        "arm": arm,
        "group": group,
        "split": split,
        "pin": pin,
        "revision": task["base_commit"],
        "versions": versions,
        "issue_sha256": hashlib.sha256(task["problem_statement"].encode()).hexdigest(),
        "model": MODEL if key_file else "deterministic",
        "step_limit": steps,
        "wall_seconds": TIME_LIMIT,
        "arm_usd": budget / USD,
        "seed": 7,
        "temperature": 0,
        "driver_sha256": sha(Path(__file__)),
    }
    write(dest / "manifest.json", meta)
    if arm == "SWE-agent":
        model = client
    else:
        model = MeteredMini(client, config["model"]) if client else smoke_model(preview=arm.endswith("-Preview"))
    started = time.monotonic()
    print("start", ident, mode, flush=True)
    with ExitStack() as stack:
        env = stack.enter_context(workspace(task, pin))
        agent = agent_for(stack, env, model, task, config, data, dest, arm, pin)
        try:
            final = agent.run(task["problem_statement"])
        except ProviderError as error:
            write(dest / "error.json", {"reason": str(error), "usage": ledger.summary(ident)})
            print("Provider error", error, ledger.summary(ident), flush=True)
            raise
        diff = final.get("submission", "") or ""
        if not key_file and "b_smoke.py" not in diff and final.get("exit_status") != "NoViableCandidate":
            raise ValueError("Smoke did not submit")
        (dest / "prediction.patch").write_bytes(diff.encode())
        usage = ledger.summary(ident) if ledger else {}
        report = meta | {
            "exit": final.get("exit_status"),
            "elapsed": round(time.monotonic() - started, 2),
            "calls": usage["requests"].get("charged", 0) if ledger else agent.n_calls,
            "steps": agent.n_calls,
            "progress": agent.serialize()["info"].get("b46_progress", []),
            "usage": usage,
            "patch_sha256": sha(dest / "prediction.patch"),
            "patch_bytes": len(diff.encode()),
            "b42": agent.serialize()["info"].get("b42_delivery", {}),
        }
        if arm == "SWE-agent":
            report["swe"] = agent.serialize()["info"]
        if arm in TEAM:
            from b_bc import summary

            report["c"] = summary(agent, diff)
            if hasattr(agent, "paired_summary"):
                report["b46"] = agent.paired_summary(diff)
            if arm.startswith("ABC-"):
                report["a"] = agent.a_summary(diff)
        if isinstance(getattr(agent, "judge", None), FrozenVerifier):
            plan = agent.judge.plan
            report["b46"] = agent.serialize()["info"]["b46_v7"] | {
                "verification_status": final.get("verification_status", "unknown"),
                "input_id": plan["input_id"],
                "probe_usage": plan["usage"],
            }
            write(dest / "visible.json", agent.judge.audit)
        write(dest / "result.json", report)
    print(ident, report["exit"], report["calls"], report["patch_bytes"], usage, flush=True)
    if ledger:
        print("Combined spend", ledger.summary(), flush=True)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("home", type=Path)
    parser.add_argument("key", help="Public SWE-bench instance id")
    parser.add_argument("arm", choices=tuple(MODES))
    parser.add_argument("group")
    parser.add_argument("--split", choices=("dev", "holdout01"), default="dev")
    parser.add_argument("--paid", action="store_true")
    parser.add_argument("--key-file", type=Path)
    args = parser.parse_args()
    if args.paid != bool(args.key_file):
        parser.error("Supply both --paid and --key-file for billable inference, neither for smoke")
    logging.disable(logging.INFO)
    run(args.home, args.key, args.arm, args.group, args.key_file, split=args.split)
