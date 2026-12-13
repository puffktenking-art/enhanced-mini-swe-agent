"""Reassess existing pairs without calling a model, using independent per-candidate checks."""

import logging
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

import typer

from experiments.v10.run import REPO
from experiments.v10.sandbox import sandbox
from experiments.v10.score import ROOT, digest, encode
from experiments.v11.checks import apply_source
from experiments.v11.inspect_dev import hashes
from experiments.v11.visible import measure
from experiments.v12.alternatives import _tree
from experiments.v12.inputs import ALTS, PREVIOUS, RUN, protocol, read, routed_inputs
from experiments.v12.model import PRIOR
from experiments.v12.paired import packages_for, probe
from experiments.v12.run import verify_case
from experiments.v12.score import Batch, ledger_totals, verified_source
from minisweagent.enhanced.v121.frontier import decide
from minisweagent.enhanced.v121.semantic import semantic_change

DEST = Batch(ROOT, "dev-01-guarded")
WORK = RUN.directory / "review-01"


def write(path: Path, value: dict) -> None:
    with path.open("xb") as fp:
        fp.write(encode(value))


def candidates(row: dict) -> dict[str, bytes]:
    case = row["instance_id"]
    sources = {
        "previous_review": PREVIOUS.directory / PREVIOUS.name / case / "revision.patch",
        "new_review": RUN.source / case / "proposal.patch",
        "historical": ALTS / case / "alternative.patch",
    }
    unique = {}
    for label, path in sources.items():
        if path.is_file():
            patch = path.read_bytes()
            if patch and patch != row["current"].encode() and patch not in unique.values():
                unique[label] = patch
    return unique


def plan(rows: list[dict]) -> dict:
    manifest, _, proof = verified_source(RUN)
    if protocol(rows) != read(RUN.source / "plan.json"):
        raise ValueError("Inputs changed")
    folders = ["experiments/v121", "src/minisweagent/enhanced/v121"]
    return {
        "split": "dev",
        "input": manifest["sha256"],
        "certificate": digest(proof),
        "mode": "reuse receipts, no new calls, AST and paired behavior checks",
        "code": hashes([p.relative_to(REPO).as_posix() for f in folders for p in (REPO / f).glob("*.py")]),
        "pool": {
            row["instance_id"]: {label: digest(patch) for label, patch in candidates(row).items()} for row in rows
        },
    }


def scripts_for(row: dict, raw: dict) -> dict:
    scripts = {}
    for p in row["evidence"]["probes"]:
        scripts[p["name"]] = (row["evidence"]["scripts"][p["name"]], p["kind"], p["base"], p["draft"])
    for t in raw["trials"]:
        text = (RUN.source / row["instance_id"] / t["name"] / "check.py.txt").read_bytes()
        if digest(text) != t["sha256"]:
            raise ValueError("Changed paired assertion")
        scripts[t["name"]] = (text.decode(), "paired", t["base"], t["draft"])
    return scripts


def compare(row: dict, raw: dict, folder: Path, patch: bytes) -> dict:
    folder.mkdir()
    code = patch.decode()
    head = row["base_commit"]
    alt = row["alt"]
    with sandbox(row) as env:
        if not semantic_change(env, code, expected_head=head):
            return {"accepted": False, "reason": "no_verified_ast_change"}
        if _tree(env, code) == alt["current_tree"]:
            return {"accepted": False, "reason": "same_tree"}
    visible = measure(row, code, alt["targets"], folder / "visible")
    if any(visible[k] != "passed" for k, v in alt["current"].items() if v == "passed"):
        return {"accepted": False, "reason": "lost_visible"}
    scripts = scripts_for(row, raw)
    # Only branches with a possible strict gain need the more expensive isolated replay.
    if not any(
        v == "failed" and alt["base"][k] == "passed" and visible[k] == "passed" for k, v in alt["current"].items()
    ) and not any(b == "failed" and a in ("failed", "passed") for _, _, a, b in scripts.values()):
        return {"accepted": False, "reason": "no_gain"}
    checks = []
    with sandbox(row) as env:
        apply_source(env, code, head)
        for name, (text, kind, base, current) in scripts.items():
            result = probe(env, text, packages_for(row["current"]), folder / name)
            checks.append({"name": name, "kind": kind, "base": base, "current": current, "candidate": result["status"]})
    verdict = decide(alt["base"], alt["current"], visible, checks)
    return asdict(verdict) | {"checks": checks}


def review(row: dict) -> dict:
    case = row["instance_id"]
    folder = WORK / case
    folder.mkdir()
    raw = verify_case(row)
    pool = candidates(row)
    results = {name: compare(row, raw, folder / name, patch) for name, patch in pool.items()}
    for name, result in results.items():
        write(folder / name / "verdict.json", result)
    admissible = [k for k, v in results.items() if v["accepted"]]
    selected = max(
        admissible,
        key=lambda k: (results[k]["restored"], results[k]["improvements"], -len(pool[k])),
        default="previous",
    )
    data = {"case": case, "selected": selected, "verdicts": results}
    write(folder / "summary.json", data)
    print(case, selected, flush=True)
    return data


def audit(row: dict, result: dict) -> tuple[dict, bytes]:
    case = row["instance_id"]
    folder = WORK / case
    raw = verify_case(row)
    pool = candidates(row)
    if read(folder / "summary.json") != result or result["case"] != case or pool.keys() != result["verdicts"].keys():
        raise ValueError("Incomplete selection record")
    selected = result["selected"]
    patch = row["current"].encode()
    origin = row["previous"]["origin"]
    status = row["previous"]["exit_status"]
    if selected != "previous":
        patch = pool[selected]
        detail = folder / selected
        scripts = scripts_for(row, raw)
        checks = [
            {
                "name": name,
                "kind": kind,
                "base": a,
                "current": b,
                "candidate": read(detail / name / "probe.json")["status"],
            }
            for name, (_, kind, a, b) in scripts.items()
        ]
        visible = read(detail / "visible" / "repository.json")["tests"]
        verdict = decide(row["alt"]["base"], row["alt"]["current"], visible, checks)
        if not verdict.accepted or asdict(verdict) | {"checks": checks} != result["verdicts"][selected]:
            raise ValueError("Replacement not justified")
        origin, status = "explicit", "Submitted"
        if selected == "new_review":
            status = raw["review_exit"]
        if selected == "previous_review":
            status = read(PREVIOUS.directory / PREVIOUS.name / case / "result.json")["review_exit"]
        if status != "Submitted":
            origin = "checkpoint"
    record = {k: raw[k] for k in ("instance_id", "base_commit", "image", "calls", "cost_usd", "seconds")}
    return record | {
        "origin": origin,
        "exit_status": status,
        "sha256": digest(patch),
        "selection": selected,
        "review_sha256": digest(encode(result)),
        "additional_calls": 0,
        "additional_cost_usd": 0,
    }, patch


def publish(rows: list[dict], policy: dict, reviews: list[dict]) -> None:
    if plan(routed_inputs()) != policy:
        raise ValueError("Changed during review")
    records = {}
    DEST.source.mkdir(exist_ok=False)
    write(DEST.source / "plan.json", policy)
    for row, reviewed in zip(rows, reviews, strict=True):
        result, patch = audit(row, reviewed)
        case = row["instance_id"]
        output = DEST.source / case
        output.mkdir()
        (output / "candidate.patch").write_bytes(patch)
        write(output / "result.json", result)
        records[case] = result
    total, ledger = ledger_totals(DEST, records)
    write(
        DEST.source / "verified.json",
        {
            "split": "dev",
            "plan_sha256": digest(encode(policy)),
            "total_units": total,
            "prior_units": PRIOR,
            "ledger_sha256": ledger,
            "candidates": {c: {"result": digest(encode(r)), "patch": r["sha256"]} for c, r in records.items()},
        },
    )
    manifest, _, _ = verified_source(DEST)
    print("Guarded source", manifest["sha256"], dict(Counter(r["selection"] for r in records.values())))


def main(workers: int = typer.Option(3, min=1, max=4)) -> None:
    logging.disable(logging.CRITICAL)
    rows = routed_inputs()
    policy = plan(rows)
    if DEST.source.exists() or DEST.frozen.exists() or DEST.official.exists():
        raise FileExistsError("Refusing to replace prior decisions")
    WORK.mkdir(exist_ok=False)
    write(WORK / "plan.json", policy)
    with ThreadPoolExecutor(workers) as pool:
        reviews = list(pool.map(review, rows))
    publish(rows, policy, reviews)


if __name__ == "__main__":
    typer.run(main)
