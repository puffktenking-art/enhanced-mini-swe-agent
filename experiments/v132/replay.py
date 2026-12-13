"""A paired forced-limit delivery experiment. The historic drafts already exist, no generation."""

import base64
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import typer

from experiments.v10.sandbox import cases, sandbox
from experiments.v12.alternatives import _tree
from experiments.v13.cohort import REPO, ROOT, emit, read, sha, stamp
from experiments.v13.offline import PRIOR_DRAFTS
from experiments.v13.run import write_new
from experiments.v13.score import ARMS, Batch, verify
from experiments.v131.visible import compare, measure, targets
from experiments.v132.recovery import RecoveryAgent
from minisweagent.enhanced.v13.agent import BudgetAgent
from minisweagent.enhanced.v101 import admit
from minisweagent.models.test_models import DeterministicModel, make_output

ORIGINAL = "1d46158f89c24c86cdde30019578e58f432ecf8dc973cad4c442148082145ace"
RUN = Batch(ROOT, "forced-01")
OUT = ROOT / "runs/v132/forced-01"
app = typer.Typer(add_completion=False, pretty_exceptions_enable=False)


def frozen(name: str, expected: str) -> dict[str, str]:
    raw = (ROOT / "runs/v10" / name / "predictions.jsonl").read_bytes()
    if sha(raw) != expected:
        raise ValueError("Changed original development draft collection")
    return {item["instance_id"]: item["model_patch"] for item in map(json.loads, raw.splitlines())}


def protocol() -> tuple[dict, list[dict]]:
    rows = cases(ROOT)
    ids = [r["instance_id"] for r in rows]
    raw = frozen("freeze-dev-01", ORIGINAL)
    reference = frozen("freeze-dev-01-source", PRIOR_DRAFTS)
    if not (set(ids) == raw.keys() == reference.keys()) or len(ids) != 23 or not all(raw.values()):
        raise ValueError("Dev coverage mismatch")
    files = [
        REPO / p
        for p in (
            "experiments/v10/sandbox.py",
            "experiments/v11/visible.py",
            "experiments/v9/repository.py",
            "experiments/v12/alternatives.py",
            "experiments/v131/visible.py",
        )
    ]
    for part in ("experiments/v13", "experiments/v132", "src/minisweagent"):
        files.extend((REPO / part).rglob("*.py"))
    return {
        "split": "dev",
        "ids": ids,
        "inputs": ORIGINAL,
        "comparison_only": PRIOR_DRAFTS,
        "purpose": "Forced stop after one deterministic action applying the same frozen historical draft. "
        "No new model calls. Measures delivery of existing content, not first-pass problem solving.",
        "arms": {"control": "V13", "member-a": "V13.2 verified mixed checkout recovery"},
        "policy": "Independent fresh checkouts. No replacement for rejected, withdrawn or absent edits. "
        "If a source-only projection is the only new route, recheck on the original visible tests "
        "in fresh base and source-only containers. Preserve all baseline passes. Missing results fail closed.",
        "metric": "Frozen paired official resolutions / 23. Empty returns stay in the denominator.",
        "api_calls": 0,
        "targets": {r["instance_id"]: targets(r) for r in rows},
        "code": {p.relative_to(REPO).as_posix(): sha(p.read_bytes()) for p in sorted(files)},
    }, rows


def fixed() -> list[dict]:
    plan, rows = protocol()
    locked = read(RUN.directory / "plan.json")
    locked.pop("locked")
    if plan != locked:
        raise ValueError("Study plan changed")
    return rows


@app.command()
def lock() -> None:
    plan, _ = protocol()
    RUN.directory.mkdir()
    OUT.mkdir(parents=True)
    emit(RUN.directory / "plan.json", plan | {"locked": stamp()})
    print("Locked", len(plan["ids"]), "paired dev replays", sha((RUN.directory / "plan.json").read_bytes()))


def judgment(base: dict, source: dict) -> dict:
    verdict = compare(base, base, source)
    valid = "passed" in base.values() and "error" not in base.values() and "error" not in source.values()
    return verdict | {"allowed": valid and verdict["allowed"], "protected": list(base.values()).count("passed")}


def independent(row: dict, patch: str, out: Path) -> bool:
    base = measure(row, "", out / "base")
    after = measure(row, patch, out / "source")
    result = judgment(base, after)
    emit(out / "proof.json", result | {"sha256": sha(patch.encode())})
    return result["allowed"]


def replay(row: dict, arm: str, draft: str, reference: str) -> dict:
    case = row["instance_id"]
    dest = OUT / arm / case
    if (dest / "record.json").exists():
        return check(row, arm)[0]
    dest.mkdir(parents=True)
    encoded = base64.b64encode(draft.encode()).decode("ascii")
    output = make_output(
        "Apply historic draft", [{"command": f"printf %s {encoded} | base64 -d | git apply -"}], cost=0
    )
    model = DeterministicModel(outputs=[output], cost_per_call=0)
    with sandbox(row) as env:
        common = dict(step_limit=1, structured_issue=False, local_issue_analysis=False, visible_test_feedback=False)
        if arm == "member-a":
            agent = RecoveryAgent(model, env, verify_source=lambda patch: independent(row, patch, dest), **common)
        else:
            agent = BudgetAgent(model, env, **common)
        result = agent.run(task=row["problem_statement"])
        if (
            result["exit_status"] != "LimitsExceeded"
            or agent.n_calls != 1
            or agent.messages[-2]["extra"]["returncode"] != 0
            or agent.cost
        ):
            raise ValueError("Expected one successful offline edit followed by a forced limit")
        patch = result.get("submission", "")
        if patch and (
            result.get("submission_origin") != "checkpoint"
            or admit(env, patch, origin="checkpoint", expected_head=row["base_commit"]) != ("unchanged", patch)
        ):
            raise ValueError("Not a source-only checkpoint")
        # Equality checks use the prior source manifest only after the agent has returned.
        if patch and _tree(env, patch) != _tree(env, reference):
            raise ValueError("Replay produced different source")
    write_new(dest / "candidate.patch", patch.encode())
    record = {
        "instance_id": case,
        "base": row["base_commit"],
        "image": row["image"],
        "arm": arm,
        "input": sha(draft.encode()),
        "sha256": sha(patch.encode()),
        "returned": bool(patch),
        "byte_equal": patch == reference,
        "type": result["exit_status"],
        "checkpoint": agent.checkpoints,
        "route": result.get("checkpoint_route", "normal" if patch else "empty"),
        "api_calls": 0,
    }
    emit(dest / "record.json", record)
    return record


def check(row: dict, arm: str) -> tuple[dict, str]:
    case = row["instance_id"]
    root = OUT / arm / case
    record = read(root / "record.json")
    patch = (root / "candidate.patch").read_bytes()
    raw = frozen("freeze-dev-01", ORIGINAL)[case].encode()
    ref = frozen("freeze-dev-01-source", PRIOR_DRAFTS)[case].encode()
    if (
        (record["instance_id"], record["base"], record["image"], record["arm"])
        != (case, row["base_commit"], row["image"], arm)
        or record["input"] != sha(raw)
        or record["sha256"] != sha(patch)
        or record["returned"] != bool(patch)
        or record["byte_equal"] != (ref == patch)
        or record["type"] != "LimitsExceeded"
        or record["api_calls"]
        or (patch and record["checkpoint"].get("sha256") != sha(patch))
    ):
        raise ValueError("Changed delivery receipt")
    if record["route"] == "independently_tested_source":
        results = [read(root / side / "repository.json")["tests"] for side in ("base", "source")]
        verdict = judgment(*results)
        if (
            arm != "member-a"
            or not patch
            or raw == ref
            or not verdict["allowed"]
            or set(results[0]) != set(targets(row))
            or read(root / "proof.json") != verdict | {"sha256": sha(patch)}
        ):
            raise ValueError("Invalid recovery evidence")
    elif record["route"] != ("normal" if patch else "empty"):
        raise ValueError("Unknown delivery route")
    return record, patch.decode()


@app.command()
def run() -> None:
    logging.disable(logging.CRITICAL)
    rows = fixed()
    raw = frozen("freeze-dev-01", ORIGINAL)
    ref = frozen("freeze-dev-01-source", PRIOR_DRAFTS)
    if (RUN.directory / "frozen").exists():
        raise FileExistsError("Closed replay")
    with ThreadPoolExecutor(2) as pool:
        for row in rows:
            case = row["instance_id"]
            jobs = [pool.submit(replay, row, arm, raw[case], ref[case]) for arm in ARMS]
            print(case, [j.result()["route"] for j in jobs], flush=True)


def rebuild() -> tuple[dict, dict]:
    rows = fixed()
    values, records = {}, {}
    for arm in ARMS:
        data = []
        records[arm] = []
        for row in rows:
            record, patch = check(row, arm)
            records[arm].append(record)
            item = {"instance_id": row["instance_id"], "model_name_or_path": RUN.model(arm), "model_patch": patch}
            data.append(json.dumps(item, ensure_ascii=False) + "\n")
        values[arm] = "".join(data).encode()
    return records, values


@app.command()
def freeze() -> None:
    records, values = rebuild()
    dest = RUN.directory / "frozen"
    dest.mkdir()
    emit(dest / "delivery.json", records)
    for arm, content in values.items():
        (dest / arm).mkdir()
        write_new(dest / arm / "predictions.jsonl", content)
        write_new(dest / arm / "predictions.sha256", (sha(content) + "\n").encode())
    emit(
        dest / "both.json",
        {
            "split": "dev",
            "ids": [r["instance_id"] for r in fixed()],
            "frozen": stamp(),
            "plan_sha256": sha((RUN.directory / "plan.json").read_bytes()),
            "hashes": {arm: sha(data) for arm, data in values.items()},
            "delivery": sha((dest / "delivery.json").read_bytes()),
        },
    )
    audit()


@app.command()
def audit() -> None:
    records, values = rebuild()
    pair, _ = verify(RUN)
    dest = RUN.directory / "frozen"
    if (
        read(dest / "delivery.json") != records
        or sha((dest / "delivery.json").read_bytes()) != read(dest / "both.json")["delivery"]
        or pair.predictions != values
    ):
        raise ValueError("Changed delivery or scoring input")
    print(
        "Verified",
        pair.sha256,
        {
            k: {"nonempty": sum(i["returned"] for i in v), "byte_equal": sum(i["byte_equal"] for i in v)}
            for k, v in records.items()
        },
    )


if __name__ == "__main__":
    app()
