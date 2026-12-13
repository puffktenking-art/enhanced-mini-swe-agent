"""Repeat the same repository tests and protected assertions in clean environments."""

from pathlib import Path

from experiments.v9.workspace import command
from experiments.v10.run import write
from experiments.v10.sandbox import sandbox
from experiments.v10.score import digest
from experiments.v11.checks import compare
from experiments.v11.visible import measure
from experiments.v12.alternatives import _tree
from experiments.v12.inputs import read
from experiments.v12.paired import packages_for, probe, verified_trials
from minisweagent.enhanced.v11.gate import choose
from minisweagent.enhanced.v101 import admit


def verdict(row: dict, visible: dict, probes: list[dict], paired: list[dict]) -> tuple[bool, str]:
    base = row["alt"]["base"]
    current = row["alt"]["current"]
    # A new claim needs a fresh counterexample or a confirmed repository regression.
    gain, reason = choose(base=base, draft=current, revision=visible, probes=paired)
    if not gain:
        return gain, reason
    # Old positive evidence stays protected, even if that check could not be regenerated.
    return choose(base=base, draft=current, revision=visible, probes=paired + probes)


def status(file: Path) -> str:
    return read(file)["status"]


def audit_decision(row: dict, folder: Path, trials: list[dict]) -> tuple[bool, str]:
    proposal = (folder / "proposal.patch").read_bytes()
    report = read(folder / "measurement.json")
    if report["proposal_sha256"] != digest(proposal) or report["tree"] == row["alt"]["current_tree"]:
        raise ValueError("Inconsistent revision")
    visible = read(folder / "new-visible" / "repository.json")["tests"]
    previous = [
        p | {"revision": status(folder / "new-checks" / p["name"] / "probe.json")} for p in row["evidence"]["probes"]
    ]
    new = [
        item | {"revision": status(folder / item["name"] / "revision" / "probe.json")}
        for item in verified_trials(folder, trials)
    ]
    answer = verdict(row, visible, previous, new)
    if (
        report["visible"] != visible
        or report["previous"] != previous
        or report["new"] != new
        or answer != (report["accept"], report["reason"])
    ):
        raise ValueError("Decision disagrees with raw evidence")
    return answer


def evaluate(row: dict, patch: str, trials: list[dict], folder: Path) -> tuple[bool, str]:
    evidence = verified_trials(folder, trials)
    if not patch or patch == row["current"]:
        return False, "no_new_source"
    if not evidence and row["route"] != "regression":
        return False, "no_counterexample"
    packages = packages_for(row["current"])
    new = []
    with sandbox(row) as env:
        if admit(env, patch, origin="explicit", expected_head=row["base_commit"]) != ("unchanged", patch):
            return False, "source_rejected"
        fingerprint = _tree(env, patch)
        if fingerprint == row["alt"]["current_tree"]:
            return False, "same_tree"
        # The index contains exactly the proposed files. Materialize it only inside this disposable checkout.
        command(env, ["git", "checkout-index", "--force", "--all"])
        for item in evidence:
            destination = folder / item["name"]
            script = (destination / "check.py.txt").read_bytes().decode()
            result = probe(env, script, packages, destination / "revision")
            new.append(item | {"revision": result["status"]})
    after = measure(row, patch, row["alt"]["targets"], folder / "new-visible")
    results = compare(row, patch, row["evidence"]["scripts"], packages, folder / "new-checks")
    previous = [p | {"revision": results[p["name"]]["status"]} for p in row["evidence"]["probes"]]
    ok, reason = verdict(row, after, previous, new)
    write(
        folder / "measurement.json",
        {
            "proposal_sha256": digest(patch.encode()),
            "tree": fingerprint,
            "visible": after,
            "previous": previous,
            "new": new,
            "accept": ok,
            "reason": reason,
        },
    )
    return audit_decision(row, folder, trials)
