"""Recheck chosen dev-only patches, then emit immutable, unscored predictions."""

import json
import shutil
from pathlib import Path

import typer

from experiments.v7.dev import digest, load
from experiments.v7.pilot import ROOT, visible
from experiments.v8.budget import Cumulative
from experiments.v8.flow import OLD_HASH, boundary, folder, history, parallel, previous, probes, verify_image
from experiments.visible_pair import save


def predictions(
    target: Path, model: str, records: list[dict], patches: dict[str, bytes], *, base_sha256: str = OLD_HASH
):
    if len(records) != 23 or len(patches) != 23 or {r["instance_id"] for r in records} != patches.keys():
        raise ValueError("Missing or duplicate dev IDs")
    if any(not patches[r["instance_id"]].strip() or digest(patches[r["instance_id"]]) != r["sha256"] for r in records):
        raise ValueError("Unverified bytes")
    tasks = [
        {
            "instance_id": row["instance_id"],
            "model_name_or_path": model,
            "model_patch": patches[row["instance_id"]].decode(),
        }
        for row in records
    ]
    payload = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in tasks).encode()
    save(
        target,
        "manifest.json",
        {
            "split": "dev",
            "base_sha256": base_sha256,
            "sha256": digest(payload),
            "cumulative_units": 40_000_000 - Cumulative(ROOT).available(),
            "cases": records,
        },
    )
    with (target / "predictions.jsonl").open("xb") as output:
        output.write(payload)
    with (target / "predictions.sha256").open("x", encoding="ascii") as output:
        output.write(digest(payload) + "\n")
    print("frozen", digest(payload), len(records), "cases", model, flush=True)


def main(name: str, plan: Path, workers: int = typer.Option(3, min=1, max=4)):
    rows, old = history()
    selections = load(plan)
    scripts, _ = probes()
    target = folder("freeze-" + name)
    if not selections or not selections.keys() <= scripts.keys() or any(old[c]["resolved"] for c in selections):
        raise ValueError("Expected reviewed replacements on previously unresolved dev cases")

    def verify(case, out):
        patch, observed = previous(case, old[case])
        image = verify_image(case)
        src = "v7"
        if case in selections:
            src = selections[case]
            parent = folder(src) / case
            result = load(parent / "result.json")
            new = (parent / "selected.patch").read_bytes()
            if not (
                result["status"] == "accepted"
                and new != patch
                and digest(new) == result["sha256"]
                and result["check"] == digest(scripts[case].encode())
                and result["image"] == image
                and set(result["observed"].values()) == {"passed"}
            ):
                raise ValueError("Candidate lacks verified evidence")
            patch, observed = new, result["observed"]
        fresh = visible(case, image, out, "verification", patch)
        if case in selections:
            fresh["public:contract"] = boundary(case, image, patch, scripts[case], out, "final-check")
        if fresh != observed:
            raise ValueError("Visible checks changed between review and freeze")
        return {
            "instance_id": case,
            "from": src,
            "revision": case in selections,
            "sha256": digest(patch),
            "draft_sha256": old[case]["patch_sha256"],
            "public": fresh["public:example"],
            "boundary": fresh.get("public:contract"),
            "repo_pass": sum(v == "passed" for k, v in fresh.items() if not k.startswith("public:")),
            "remaining_failures": [k for k, v in fresh.items() if v != "passed"],
            "status": "verified",
        }

    parallel(list(rows), target, verify, workers)
    save(target, "plan.json", selections)
    archive = target / "source-at-freeze"
    archive.mkdir()
    for p in Path(__file__).parent.glob("*.py"):
        shutil.copyfile(p, archive / p.name)
    records = [load(target / case / "result.json") for case in rows]
    patches = {case: (target / case / "verification/candidate.patch").read_bytes() for case in rows}
    predictions(target, name, records, patches)


if __name__ == "__main__":
    typer.run(main)
