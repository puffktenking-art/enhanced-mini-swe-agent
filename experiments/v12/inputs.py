"""Input seals and independent checks of frozen drafts, evidence and alternatives."""

import json
from pathlib import Path

from experiments.v10.replay import DRAFTS_SHA
from experiments.v10.run import REPO
from experiments.v10.score import ROOT, digest, encode, verify
from experiments.v11.inspect_dev import FROZEN, SMOKE, hashes, inputs
from experiments.v11.score import Batch as Previous
from experiments.v12.alternatives import SELECTED_SHA, _current, _predictions, summary
from experiments.v12.model import BATCH_CAP, CALLS, CASE_CAP, PRIOR, SECONDS
from experiments.v12.paired import packages_for
from experiments.v12.score import Batch
from minisweagent.enhanced.v12.witness import route

PREVIOUS = Previous(ROOT, "dev-01")
RUN = Batch(ROOT, "dev-01")
ALTS = RUN.directory / "alternatives-01"


def read(file: Path) -> dict:
    return json.loads(file.read_bytes())


def check_alternative(folder: Path, alt: dict, evidence: dict) -> None:
    if alt["targets"] != evidence["visible"]["targets"] or alt["base"] != evidence["visible"]["base"]:
        raise ValueError("Visible comparison changed")
    if alt["current"] != evidence["current"] or alt["evidence_sha256"] != evidence["seal"]:
        raise ValueError("Frozen evidence changed")
    if alt["evidence_origin"] == "none":
        if alt["accepted"] or alt["probes"] or alt["visible"]:
            raise ValueError("Unverified alternative")
        return
    original = [{k: probe[k] for k in ("name", "kind", "base", "draft")} for probe in alt["probes"]]
    if original != evidence["probes"]:
        raise ValueError("Alternative changed original checks")
    if alt["evidence_origin"] == "replayed":
        out = folder / alt["replay_dir"]
        if out.resolve().parent != folder.resolve():
            raise ValueError("Expected local evidence")
        if read(out / "visible/repository.json")["tests"] != alt["visible"]:
            raise ValueError("Visible replay changed")
        for item in alt["probes"]:
            if read(out / "checks" / item["name"] / "probe.json")["status"] != item["revision"]:
                raise ValueError("Replayed check changed")
    elif alt["evidence_origin"] == "same_initial_tree":
        if alt["visible"] != evidence["visible"]["draft"] or any(
            old["draft"] != new["revision"] for old, new in zip(evidence["draft_checks"], alt["probes"], strict=True)
        ):
            raise ValueError("Initial evidence changed")
    elif alt["evidence_origin"] != "same_current_tree" or alt["accepted"]:
        raise ValueError("Unknown comparison")


def routed_inputs() -> list[dict]:
    previous = verify(PREVIOUS)
    if previous["sha256"] != SELECTED_SHA:
        raise ValueError("Expected the predeclared V11 batch")
    past = {r["instance_id"]: r for r in previous["cases"]}
    archived = _predictions(ROOT / "runs/v9/original-drafts/predictions.jsonl", DRAFTS_SHA)
    tasks = []
    for row in inputs():
        case = row["instance_id"]
        patch = (PREVIOUS.frozen / case / "candidate.patch").read_bytes().decode()
        e = _current(row, row["patch"], patch)
        alt = summary(ALTS / case)
        if alt["current_sha256"] != past[case]["sha256"] or alt["original_sha256"] != digest(archived[case].encode()):
            raise ValueError("Candidate hashes do not match")
        check_alternative(ALTS / case, alt, e)
        old = {"targets": alt["targets"], "base": alt["base"], "draft": alt["current"]}
        supported = read(SMOKE / case / "probe.json")["status"] == "passed" and bool(packages_for(patch))
        action = route(old, e["probes"], supported=supported, alternative=alt["accepted"])
        serial = {"alternative": alt, "evidence": e, "route": action}
        tasks.append(
            row
            | {
                "current": patch,
                "previous": past[case],
                "evidence": e,
                "alt": alt,
                "route": action,
                "seal": digest(encode(serial)),
            }
        )
    return tasks


def protocol(rows: list[dict]) -> dict:
    folders = [
        "experiments/v10",
        "experiments/v101",
        "experiments/v11",
        "experiments/v12",
        "src/minisweagent/enhanced/v10",
        "src/minisweagent/enhanced/v101",
        "src/minisweagent/enhanced/v11",
        "src/minisweagent/enhanced/v12",
    ]
    code = [
        "experiments/v7/model.py",
        "experiments/v7/ledger.py",
        "experiments/v9/probe.py",
        "experiments/v9/repository.py",
        "experiments/v9/workspace.py",
        "src/minisweagent/agents/default.py",
        "src/minisweagent/enhanced/testing/core.py",
        "src/minisweagent/config/benchmarks/swebench.yaml",
    ]
    code.extend(p.relative_to(REPO).as_posix() for f in folders for p in sorted((REPO / f).glob("*.py")))
    return {
        "split": "dev",
        "archive": DRAFTS_SHA,
        "initial": FROZEN,
        "previous": SELECTED_SHA,
        "prior_units": PRIOR,
        "ceiling_units": BATCH_CAP,
        "case_cap": CASE_CAP,
        "calls": CALLS,
        "seconds": SECONDS,
        "code": hashes(code),
        "evidence": {row["instance_id"]: row["seal"] for row in rows},
        "route": {row["instance_id"]: row["route"] for row in rows},
    }
