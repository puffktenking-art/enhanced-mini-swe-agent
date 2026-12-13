"""Compare historical DefaultAgent drafts to frozen V11 choices using only public development evidence."""

import json
import logging
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import typer

from experiments.v9.workspace import command, package
from experiments.v10.replay import DRAFTS_SHA
from experiments.v10.sandbox import sandbox
from experiments.v10.score import ROOT, digest, encode
from experiments.v11.checks import SLOTS, compare, sources
from experiments.v11.visible import inputs, measure
from minisweagent.enhanced.v11.gate import choose
from minisweagent.enhanced.v101 import admit
from minisweagent.environments.docker import DockerEnvironment

SELECTED_SHA = "b69227a71547950455962486ca700ff4c130aaf0ccb90791bc91b0debd0548d6"
V11 = ROOT / "runs/v11"


def _read(path: Path) -> dict:
    return json.loads(path.read_bytes())


def _predictions(path: Path, expected: str) -> dict[str, str]:
    data = path.read_bytes()
    if digest(data) != expected:
        raise ValueError("Changed predictions")
    records = list(map(json.loads, data.splitlines()))
    patches = {r["instance_id"]: r["model_patch"] for r in records}
    if len(records) != 23 or len(patches) != len(records):
        raise ValueError("Expected one prediction per development case")
    return patches


def _current(row: dict, initial: str, selected: str) -> dict:
    case = row["instance_id"]
    choice = V11 / "dev-01" / case
    record = _read(choice / "result.json")
    visible = _read(V11 / "visible-01" / case / "summary.json")
    checks = _read(V11 / "checks-01" / case / "summary.json")
    scripts = _read(V11 / "checks-01" / case / "checks.json")
    seal = digest(encode({"items": (visible, checks, scripts)}))
    if (
        (V11 / "freeze-dev-01" / case / "candidate.patch").read_bytes() != selected.encode()
        or any(record[key] != row[key] for key in ("instance_id", "image", "base_commit"))
        or record["evidence_sha256"] != seal
        or record["sha256"] != digest(selected.encode())
        or record["accepted"] != (initial != selected)
        or {record["draft_sha256"], visible["sha256"], checks["draft_sha256"]} != {digest(initial.encode())}
        or {visible["instance_id"], checks["instance_id"]} != {case}
        or len(visible["targets"]) != 32
        or any(list(visible[key]) != visible["targets"] for key in ("base", "draft"))
        or digest(encode(scripts)) != checks["checks_sha256"]
        or set(scripts) != {p["name"] for p in checks["probes"]}
        or any(p["kind"] != SLOTS[p["name"]] for p in checks["probes"])
    ):
        raise ValueError("Changed public evidence or candidate")
    current = visible["draft"]
    probes = checks["probes"]
    if record["accepted"]:
        review = _read(choice / "review.json")
        if (
            review["revision_sha256"] != record["sha256"]
            or [{key: p[key] for key in ("name", "kind", "base", "draft")} for p in review["probes"]] != probes
            or review["visible"] != _read(choice / "revision-visible/repository.json")["tests"]
            or any(
                _read(choice / "revision-checks" / p["name"] / "probe.json")["status"] != p["revision"]
                for p in review["probes"]
            )
            or choose(base=visible["base"], draft=current, revision=review["visible"], probes=review["probes"])
            != (True, record["status"])
        ):
            raise ValueError("Unverified V11 selection")
        current = review["visible"]
        probes = [{**p, "draft": r["revision"]} for p, r in zip(probes, review["probes"], strict=True)]
    return {
        "current": current,
        "probes": probes,
        "visible": visible,
        "scripts": scripts,
        "draft_checks": checks["probes"],
        "seal": seal,
    }


def _tree(env: DockerEnvironment, patch: str) -> str:
    """Build an index from the same HEAD each time, leaving the worktree untouched."""
    command(env, ["git", "read-tree", "HEAD"])
    if patch:
        command(env, ["git", "apply", "--cached", "--whitespace=nowarn", "-"], data=patch.encode())
    return command(env, ["git", "write-tree"]).decode().strip()


def decision(result: dict) -> tuple[bool, str]:
    if result["admission"] in {"empty", "rejected"}:
        return False, result["admission"]
    if result["alternative_tree"] == result["current_tree"]:
        return False, "same_tree"
    return choose(base=result["base"], draft=result["current"], revision=result["visible"], probes=result["probes"])


def summary(folder: Path) -> dict:
    """Read one immutable comparison, checking the candidate hash and recomputing the selection."""
    record = _read(folder / "summary.json")
    if record["instance_id"] != folder.name or decision(record) != (record["accepted"], record["reason"]):
        raise ValueError("Changed alternative decision")
    patch = folder / "alternative.patch"
    if record["admission"] in {"unchanged", "source_only"}:
        if digest(patch.read_bytes()) != record["alternative_sha256"]:
            raise ValueError("Changed alternative patch")
    elif patch.exists() or record["alternative_sha256"] != digest(b""):
        raise ValueError("Unexpected inadmissible candidate")
    return record


def _fresh(folder: Path, stem: str) -> Path:
    out = folder / stem
    index = 1
    while out.exists():
        index += 1
        out = folder / f"{stem}-{index:02d}"
    out.mkdir()
    return out


def assess(row: dict, original: str, initial: str, selected: str, root: Path) -> dict:
    evidence = _current(row, initial, selected)
    visible = evidence["visible"]
    folder = root / row["instance_id"]
    folder.mkdir(exist_ok=True)
    result = {
        "instance_id": row["instance_id"],
        "base_commit": row["base_commit"],
        "image": row["image"],
        "original_sha256": digest(original.encode()),
        "draft_sha256": digest(initial.encode()),
        "current_sha256": digest(selected.encode()),
        "evidence_sha256": evidence["seal"],
        "targets": visible["targets"],
        "base": visible["base"],
        "current": evidence["current"],
    }
    if (folder / "summary.json").exists():
        saved = summary(folder)
        if any(saved[k] != v for k, v in result.items()):
            raise ValueError("Different comparison inputs")
        return saved

    with sandbox(row) as env:
        mode, alternative = admit(
            env, original, origin="explicit" if original else "empty", expected_head=row["base_commit"]
        )
        current_tree = _tree(env, selected)
        initial_tree = current_tree if selected == initial else _tree(env, initial)
        alternative_tree = _tree(env, alternative) if alternative else ""
    result.update(
        admission=mode,
        alternative_sha256=digest(alternative.encode()),
        current_tree=current_tree,
        draft_tree=initial_tree,
        alternative_tree=alternative_tree,
    )
    if alternative:
        path = folder / "alternative.patch"
        if not path.exists():
            with path.open("xb") as stream:
                stream.write(alternative.encode())
        if path.read_bytes() != alternative.encode():
            raise ValueError("Conflicting previously admitted patch")

    probes = evidence["probes"]
    if not alternative:
        origin, measured, statuses = "none", {}, {}
    elif alternative_tree == current_tree:
        origin, measured = "same_current_tree", evidence["current"]
        statuses = {p["name"]: p["draft"] for p in probes}
    elif alternative_tree == initial_tree:
        origin, measured = "same_initial_tree", visible["draft"]
        statuses = {p["name"]: p["draft"] for p in evidence["draft_checks"]}
    else:
        origin = "replayed"
        out = _fresh(folder, "replay")
        result["replay_dir"] = out.name
        measured = measure(row, alternative, visible["targets"], out / "visible")
        packages = {package(name) for name in sources(initial)}
        observations = compare(row, alternative, evidence["scripts"], packages, out / "checks")
        statuses = {key: item["status"] for key, item in observations.items()}
    result.update(
        evidence_origin=origin,
        visible=measured,
        probes=[p | {"revision": statuses[p["name"]]} for p in probes] if alternative else [],
    )
    result["accepted"], result["reason"] = decision(result)
    with (folder / "summary.json").open("xb") as stream:
        stream.write(encode(result))
    print(row["instance_id"], mode, origin, result["reason"], flush=True)
    return summary(folder)


def summarize(records: list[dict]) -> dict:
    if len({r["instance_id"] for r in records}) != len(records):
        raise ValueError("Duplicate development results")
    return {
        "count": len(records),
        "accepted": [r["instance_id"] for r in records if r["accepted"]],
        **{key: dict(Counter(r[key] for r in records)) for key in ("admission", "reason", "evidence_origin")},
    }


def main(name: str, workers: int = typer.Option(3, min=1, max=3)) -> None:
    if not re.fullmatch(r"alternatives-[a-z0-9-]+", name):
        raise ValueError("Expected alternatives-*")
    logging.disable(logging.CRITICAL)
    original = _predictions(ROOT / "runs/v9/original-drafts/predictions.jsonl", DRAFTS_SHA)
    selected = _predictions(V11 / "freeze-dev-01/predictions.jsonl", SELECTED_SHA)
    tasks = inputs(ROOT)
    if original.keys() != selected.keys() or set(original) != {row["instance_id"] for row, _ in tasks}:
        raise ValueError("Unexpected development task set")
    root = ROOT / "runs/v12" / name
    root.mkdir(exist_ok=True, parents=True)
    for row, initial in tasks:
        _current(row, initial, selected[row["instance_id"]])
    print("Verified 23 original, initial and selected development candidates", flush=True)

    def work(task: tuple[dict, str]) -> dict:
        row, initial = task
        case = row["instance_id"]
        return assess(row, original[case], initial, selected[case], root)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        print(json.dumps(summarize(list(pool.map(work, tasks))), indent=2))


if __name__ == "__main__":
    typer.run(main)
