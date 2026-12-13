"""Rebuild both development submissions from the evidence before sealing for offline scoring."""

import json
from pathlib import Path

import typer

from experiments.v13.cohort import ROOT, emit, read, sha, stamp
from experiments.v13.run import write_new
from experiments.v13.score import verify
from experiments.v131.baseline import inspect
from experiments.v131.diagnose import SLOTS, passed
from experiments.v131.inputs import BATCH, OUT
from experiments.v131.receipts import audit
from experiments.v131.run import fixed_inputs, verified
from experiments.v131.visible import compare

app = typer.Typer(add_completion=False, pretty_exceptions_enable=False)


def selected(row: dict, costs: dict) -> tuple[str, dict]:
    case = row["instance_id"]
    root = OUT / "selection" / case
    _, diag = fixed_inputs(row)
    result = read(root / "result.json")
    source = result["selected"]
    patch = (root / "candidate.patch").read_bytes()
    if (
        result["case"] != case
        or result["cost_units"] != costs["cost_units"]
        or result["sha256"] != sha(patch)
        or not patch
        or costs["approved"]
        and diag["route"] != "challenge"
    ):
        raise ValueError("Invalid candidate or budget evidence")
    if source == "current":
        if patch != row["current"].encode():
            raise ValueError("Incumbent changed")
    else:
        if source not in ("repair", "first") or diag["route"] != "challenge":
            raise ValueError("Unevidenced replacement")
        if source == "repair":
            if not costs["approved"] or (OUT / "repair" / case / "proposal.patch").read_bytes() != patch:
                raise ValueError("Proposal is not bound to a confirmed failure")
        elif not passed(diag["status"]["first"]) or patch != row["first"].encode():
            raise ValueError("First pass is not admissible")
        final = root / source
        decision = read(final / "decision.json")
        status = read(final / "behavior/status.json")
        trials = {k: read(final / "behavior" / k / "probe.json") for k in SLOTS}
        visible = read(final / "visible/repository.json")["tests"]
        ref = inspect(row)["tests"]
        replay = compare(ref["base"], ref["current"], visible)
        if (
            not decision["eligible"]
            or decision["reason"] != "verified"
            or (final / "candidate.patch").read_bytes() != patch
            or not passed(status)
            or decision["checks"] != status
            or not replay["allowed"]
            or len(replay["restored"]) != decision["restored"]
            or any(r["status"] != "passed" or r["assertions"] < 1 for r in trials.values())
            or patch == row["current"].encode()
        ):
            raise ValueError("Unverified behavior or regression")
    return patch.decode(), result


def line(case: str, arm: str, patch: str) -> bytes:
    item = {"instance_id": case, "model_name_or_path": BATCH.model(arm), "model_patch": patch}
    return (json.dumps(item, ensure_ascii=False) + "\n").encode()


def rebuild() -> tuple[dict, dict[str, bytes]]:
    rows = verified()
    ids = [r["instance_id"] for r in rows]
    ledger = audit(ROOT, ids)
    values, records = {"member-a": b"", "control": b""}, []
    for row in rows:
        case = row["instance_id"]
        patch, receipt = selected(row, ledger["by_case"][case])
        values["member-a"] += line(case, "member-a", patch)
        values["control"] += line(case, "control", row["current"])
        records.append(receipt)
    proof = {
        "split": "dev",
        "ids": ids,
        "control": "V12.1",
        "member-a": "V13.1",
        "plan": sha((OUT / "plan.json").read_bytes()),
        "diagnoses": sha((OUT / "diagnosed.json").read_bytes()),
        "selections": records,
        "audit": ledger,
        "evidence": inventory(OUT),
    }
    return proof, values


def inventory(folder: Path) -> dict[str, str]:
    return {
        p.relative_to(folder).as_posix(): sha(p.read_bytes())
        for p in sorted(folder.rglob("*"))
        if p.is_file() and p != folder / "sealed.json"
    }


@app.command()
def freeze() -> None:
    proof, values = rebuild()
    root = BATCH.directory
    root.mkdir()
    emit(root / "plan.json", proof)
    sealed = root / "frozen"
    sealed.mkdir()
    hashes = {}
    for arm, contents in values.items():
        dest = sealed / arm
        dest.mkdir()
        hashes[arm] = sha(contents)
        write_new(dest / "predictions.jsonl", contents)
        write_new(dest / "predictions.sha256", (hashes[arm] + "\n").encode())
    marker = {
        "split": "dev",
        "ids": proof["ids"],
        "frozen": stamp(),
        "plan_sha256": sha((root / "plan.json").read_bytes()),
        "hashes": hashes,
    }
    emit(sealed / "both.json", marker)
    emit(OUT / "sealed.json", {"both_sha256": sha((sealed / "both.json").read_bytes())})
    check()


@app.command()
def check() -> None:
    proof, values = rebuild()
    pair, _ = verify(BATCH)
    if (
        read(BATCH.directory / "plan.json") != proof
        or pair.predictions != values
        or read(OUT / "sealed.json")["both_sha256"] != pair.sha256
    ):
        raise ValueError("Unexpected paired freeze")
    changed = [r["case"] for r in proof["selections"] if r["selected"] != "current"]
    print("Verified", pair.sha256, "changed", changed, "project units", proof["audit"]["project_units"])


if __name__ == "__main__":
    app()
