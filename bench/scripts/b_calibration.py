"""Freeze discriminating controls before generating evaluation predictions."""

import argparse
import hashlib
from pathlib import Path

from b42_sources import read, sha, write


def qualify(task: dict, original: dict, reference: dict) -> dict:
    key = task["instance_id"]
    expected = {"instance_id": key, "base": task["base_commit"], "image": task["image_id"]}
    if any(result[k] != value for result in (original, reference) for k, value in expected.items()):
        raise ValueError(f"Calibration metadata mismatch for {key}")
    empty = hashlib.sha256(b"").hexdigest()
    if original["patch_sha256"] != empty or reference["patch_sha256"] == empty:
        raise ValueError(f"Invalid control patches for {key}")
    if any(original.get(k) != reference.get(k) for k in ("script_sha256", "httpbin")):
        raise ValueError(f"Mismatched control environments for {key}")
    return expected | {
        "script_sha256": original["script_sha256"],
        "httpbin": original.get("httpbin"),
        "original": original["status"],
        "reference": reference["status"],
        "eligible": original["status"] == "unresolved" and reference["status"] == "resolved",
    }


def select(plan: Path, target: Path, folders: list[Path]) -> dict:
    source = read(plan)
    report = {"cohort_sha256": sha(plan), "primary": [], "extension": [], "controls": {}}
    for wave in ("primary", "extension"):
        for task in source[wave]:
            key = task["instance_id"]
            if key in report["controls"]:
                raise ValueError("Repeated calibration key")
            folder = next((p / key for p in folders if (p / key).exists()), None)
            if not folder:
                raise ValueError(f"No controls for {key}")
            control = qualify(task, read(folder / "original" / "grade.json"), read(folder / "reference" / "grade.json"))
            report["controls"][key] = control | {"run": folder.parent.name}
            if control["eligible"]:
                report[wave].append(key)
    if target.exists():
        if read(target) != report:
            raise ValueError("Frozen calibration would change")
    else:
        write(target, report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("folders", type=Path, nargs="+", help="Calibration directories, most recent first")
    args = parser.parse_args()
    result = select(args.plan, args.target, args.folders)
    print("Calibration", sha(args.target))
    for group in ("primary", "extension"):
        print(group, len(result[group]), *result[group])
    print("Excluded", *[k for k, v in result["controls"].items() if not v["eligible"]])
