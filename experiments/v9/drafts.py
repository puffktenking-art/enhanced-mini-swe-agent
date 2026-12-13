"""Freeze the byte-exact first submissions for the 23 Lite development issues, entirely offline."""

import json
import re
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEV_SHA256 = "ab8556ee6cf43dd248b40cfb63f70935f45a26a481ca578e76f685641e262859"
MODEL = "member-a-original-drafts"


def original(case: Path) -> tuple[bytes, dict]:
    """A pilot has its draft hash in result.json. A format failure has no submitted file."""
    generation = case / "generation.json"
    metadata = generation if generation.is_file() else case / "result.json"
    record = json.loads(metadata.read_bytes())
    candidate = case / "draft/candidate.patch"
    patch = candidate.read_bytes() if candidate.is_file() else b""
    digest = sha256(patch).hexdigest()
    if digest != record["draft_sha256"]:
        raise ValueError(f"Original draft hash mismatch for {case.name}")
    pilot = metadata != generation
    if pilot:
        if not patch.strip() or not re.fullmatch(r"pair-\d+", record.get("source", "")):
            raise ValueError(f"Missing pilot draft for {case.name}")
    elif (record["exit_status"], bool(patch.strip())) not in {("Submitted", True), ("RepeatedFormatError", False)}:
        raise ValueError(f"Inconsistent submission status for {case.name}")
    if patch and not patch.strip():
        raise ValueError(f"Whitespace is not an empty draft for {case.name}")
    return patch, {
        "instance_id": case.name,
        "sha256": digest,
        "bytes": len(patch),
        "origin": "reused_pilot" if pilot else "generation",
        "exit_status": None if pilot else record["exit_status"],
        "hash_source": metadata.name,
        "source_file": "draft/candidate.patch" if candidate.is_file() else None,
    }


def freeze(root: Path) -> None:
    public = (root / "dev-public.json").read_bytes()
    if sha256(public).hexdigest() != DEV_SHA256:
        raise ValueError("Expected the verified Lite dev projection")
    rows = json.loads(public)
    if len(rows) != 23 or len({row["instance_id"] for row in rows}) != 23:
        raise ValueError("Incomplete or duplicate development IDs")

    source = root / "runs/v7/dev-01"
    records, patches, lines = [], {}, []
    for row in rows:
        case = row["instance_id"]
        patch, record = original(source / case)
        records.append(record | {"base_commit": row["base_commit"]})
        patches[case] = patch
        prediction = {"instance_id": case, "model_name_or_path": MODEL, "model_patch": patch.decode("utf-8")}
        lines.append(json.dumps(prediction, ensure_ascii=False) + "\n")
    payload = "".join(lines).encode("utf-8")
    digest = sha256(payload).hexdigest()
    manifest = {
        "split": "dev",
        "dataset_sha256": DEV_SHA256,
        "model_name_or_path": MODEL,
        "sha256": digest,
        "source": source.relative_to(root).as_posix(),
        "nonempty": sum(bool(patch) for patch in patches.values()),
        "reused_pilots": sum(record["origin"] == "reused_pilot" for record in records),
        "cases": records,
    }

    target = root / "runs/v9/original-drafts"
    target.mkdir(parents=True, exist_ok=False)
    for record in records:
        path = target / record["instance_id"]
        path.mkdir()
        (path / "candidate.patch").write_bytes(patches[path.name])
        (path / "source.json").write_bytes((json.dumps(record, indent=2) + "\n").encode())
    (target / "predictions.jsonl").write_bytes(payload)
    (target / "predictions.sha256").write_bytes((digest + "\n").encode("ascii"))
    (target / "manifest.json").write_bytes((json.dumps(manifest, indent=2) + "\n").encode())
    print(f"Frozen {len(records)} first drafts, {manifest['nonempty']} nonempty, {manifest['reused_pilots']} pilots")
    print(digest)


if __name__ == "__main__":
    freeze(ROOT)
