"""Recheck every selected patch in a clean local image before writing immutable inputs."""

import json
import re
from pathlib import Path

import typer

from experiments.v7.dev import RUNS, batch, dataset, digest, folder, image_for, load
from experiments.v7.gate import accept
from experiments.v7.pilot import CASES, EXAMPLES, visible
from experiments.visible_pair import save


def verify_selection(initial: Path, selection: Path, out: Path) -> dict:
    case = initial.name
    manifest = load(initial / "manifest.json")
    image = manifest["image"]
    if (
        image_for(case) != image
        or manifest["tests"] != CASES[case][2]
        or digest(EXAMPLES[case].encode()) != manifest["public_sha256"]
    ):
        raise ValueError("Input fingerprint changed")
    candidate = (selection / "selected.patch").read_bytes()
    report = load(selection / "result.json")
    if digest(candidate) != report.get("selected_sha256", report.get("candidate_sha256")):
        raise ValueError("Patch fingerprint changed")
    base = load(initial / "base/observed.json")
    draft = load(initial / "draft/observed.json") if (initial / "draft/observed.json").exists() else base
    revised = selection != initial or report.get("status") == "accepted_revision"
    stage = "revision" if revised else "draft"
    observed = load(selection / stage / "observed.json")
    if candidate != (selection / stage / "candidate.patch").read_bytes():
        raise ValueError("Unverified patch bytes")
    if revised and not accept(base, draft, observed):
        raise ValueError("Ineligible revision")
    fresh = visible(case, image, out, "verification", candidate)
    if fresh != observed or fresh.keys() != base.keys():
        raise ValueError("Inconsistent visible evidence")
    return {
        "from": selection.parent.name,
        "instance_id": case,
        "sha256": digest(candidate),
        "draft_sha256": load(initial / "result.json").get("draft_sha256", digest(b"")),
        "revision": revised,
        "public": fresh["public:example"],
        "repo_pass": sum(value == "passed" for name, value in fresh.items() if not name.startswith("public:")),
        "remaining_failures": [name for name, value in fresh.items() if value != "passed"],
    }


def main(name: str, plan: Path, workers: int = typer.Option(3, min=1, max=4)):
    rows = dataset()
    if not re.fullmatch(r"freeze-[a-z0-9-]+", name):
        raise ValueError("Choose a new freeze-* directory")
    spec = load(plan)
    source = folder(spec["drafts"])
    if not set(spec["revisions"]) <= rows.keys():
        raise ValueError("Unknown case")
    target = RUNS / name
    target.mkdir()
    save(target, "plan.json", spec)
    for case in rows:
        (target / case).mkdir()

    def verify(case, out):
        selected = folder(spec["revisions"].get(case, spec["drafts"])) / case
        record = verify_selection(source / case, selected, out)
        save(out, "verified.json", record)

    batch(list(rows), target, verify, workers, "verify")
    manifest = []
    predictions = []
    for case in rows:
        record = load(target / case / "verified.json")
        candidate = (target / case / "verification/candidate.patch").read_bytes()
        if digest(candidate) != record["sha256"]:
            raise ValueError("Changed after verification")
        manifest.append(record)
        predictions.append(
            {"instance_id": case, "model_name_or_path": name.removeprefix("freeze-"), "model_patch": candidate.decode()}
        )
    payload = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in predictions).encode()
    save(target, "manifest.json", {"split": "dev", "cases": manifest, "sha256": digest(payload)})
    with (target / "predictions.jsonl").open("xb") as stream:
        stream.write(payload)
    with (target / "predictions.sha256").open("x", encoding="ascii") as stream:
        stream.write(digest(payload) + "\n")
    print(digest(payload), len(rows), "predictions", flush=True)


if __name__ == "__main__":
    typer.run(main)
