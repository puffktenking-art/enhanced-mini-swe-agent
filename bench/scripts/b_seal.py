"""Bind a complete Test arm to its public inputs, settings, byte hashes and settled usage before grading."""

import hashlib
import re
from pathlib import Path

import typer
from b42_sources import read, sha, write
from b_budget import MODEL, Ledger

LEGACY_C = "043f2e05e4c250c590a60ce83d8816133516b1f4"
PROTOCOL = {"model": MODEL, "seed": 7, "temperature": 0, "step_limit": 40, "wall_seconds": 600, "arm_usd": 0.30}


def validate_review(data: dict) -> None:
    arm = data["arm"]
    ident = f"{data['group']}/{data['instance_id']}/{arm}"
    if arm.startswith("ABC-") != bool(data["versions"].get("a")):
        raise ValueError(f"Unexpected A stage for {ident}")
    if "a" in data["versions"]:
        a = data["a"]
        if (
            not data["versions"].get("c")
            or a["model_calls"] != 0
            or a["issue_sha256"] != data["issue_sha256"]
            or a["submitted_sha256"] != data["patch_sha256"]
            or (data["patch_bytes"] and (not a["reviews"] or a["reviews"][-1]["candidate"] != data["patch_sha256"]))
        ):
            raise ValueError(f"Wrong A review for {ident}")
        if a.get("aligned", False) != arm.startswith("ABC-Guide") or (a.get("cue_shown") and not a.get("aligned")):
            raise ValueError(f"Wrong A mode for {ident}")
    if arm in ("BC-Current", "BC-Preview", "BC-Context-Preview") or arm.startswith("ABC-"):
        modes = data["c"]["feedback"]
        flags = {"preview", "review", "separate_checks"}
        if data["versions"]["c"] == LEGACY_C:
            if arm not in ("ABC-Check", "ABC-Guide") or flags & modes.keys():
                raise ValueError(f"Wrong legacy C settings for {ident}")
        elif any(modes.get(k) is not arm.endswith("-Preview") for k in flags):
            raise ValueError(f"Wrong C settings for {ident}")


def bind(folder: Path, ledger: Ledger, task: dict, control: dict) -> tuple[dict, tuple]:
    key, arm = folder.parent.name, folder.name
    ident = f"{folder.parent.parent.name}/{key}/{arm}"
    data = read(folder / "result.json")
    header = read(folder / "manifest.json")
    expected = PROTOCOL | {
        "instance_id": key,
        "group": folder.parent.parent.name,
        "arm": arm,
        "split": "holdout01",
        "issue_sha256": hashlib.sha256(task["problem_statement"].encode()).hexdigest(),
        "revision": task["base_commit"],
    }
    if not expected.items() <= header.items() or not header.items() <= data.items():
        raise ValueError(f"Manifest mismatch for {ident}")
    if not (
        task["instance_id"] == control["instance_id"] == key
        and control["eligible"]
        and task["base_commit"] == control["base"]
        and data["pin"]["digest"] == task["image_id"] == control["image"]
        and data["pin"].get("httpbin") == control.get("httpbin")
    ):
        raise ValueError(f"Uncalibrated input for {ident}")
    usage = data["usage"]
    if not (
        usage == ledger.summary(ident)
        and usage["held_usd"] == 0
        and 0 < data["calls"] == usage["requests"].get("charged") <= data["step_limit"]
        and 0 < usage["charged_usd"] <= data["arm_usd"]
    ):
        raise ValueError(f"Incomplete or mismatched usage for {ident}")
    trajectory = key + ".traj" if arm == "SWE-agent" else "trajectory.json"
    files = {name: sha(folder / name) for name in ("result.json", "manifest.json", "prediction.patch", trajectory)}
    if (
        files["prediction.patch"] != data["patch_sha256"]
        or data["patch_bytes"] != (folder / "prediction.patch").stat().st_size
    ):
        raise ValueError(f"Prediction mismatch for {ident}")
    if "c" in data["versions"]:
        c = data["c"]
        if c["aligned"] != bool(data["patch_bytes"]) or c["submitted_sha256"] != data["patch_sha256"]:
            raise ValueError(f"Wrong C snapshot for {ident}")
    validate_review(data)
    signature = (
        data["versions"],
        data["driver_sha256"],
        data.get("swe", {}).get("swe_commit"),
        data.get("c", {}).get("feedback"),
    )
    return files, signature


def interruption(original: Path, replacement: Path, ledger: Ledger) -> dict:
    """Allow one independent run only after a recorded transport failure with no prediction."""
    group, key, arm = original.parts[-3:]
    if any((original / name).exists() for name in ("result.json", "prediction.patch")):
        raise ValueError("Cannot replace an existing prediction")
    error = read(original / "error.json")
    if (
        error["reason"]
        not in {
            "Transport ConnectTimeout. Reservation retained.",
            "Transport SSLError. Reservation retained.",
            "Request did not complete. Reservation retained.",
        }
        or error["usage"] != ledger.summary(f"{group}/{key}/{arm}")
        or error["usage"]["requests"].get("reserved") != 1
    ):
        raise ValueError("Missing transport failure or reservation")
    if read(original / "manifest.json") != read(replacement / "manifest.json") | {"group": group}:
        raise ValueError("Recovery changed the original protocol")
    return {
        "recovery_group": replacement.parts[-3],
        "original": {name: sha(original / name) for name in ("manifest.json", "error.json")},
        "interrupted_usage": error["usage"],
    }


def seal(home: Path, arm: str, *, group: str = "h01", plan: str = "01", recovery_group: str = "") -> Path:
    names = [arm, group] + ([recovery_group] if recovery_group else [])
    if group == recovery_group or any(not re.fullmatch(r"[A-Za-z0-9_-]+", name) for name in names):
        raise ValueError("Invalid group or arm")
    bench = home / "bench"
    source = bench / "holdout01" / "tasks.json"
    if not re.fullmatch("[0-9]{2}", plan):
        raise ValueError("Invalid evaluation plan")
    cohort, controls = bench / f"cohort{plan}.json", bench / f"eligible{plan}.json"
    policy = read(controls)
    if policy["cohort_sha256"] != sha(cohort) or read(cohort)["manifest_sha256"] != sha(source):
        raise ValueError("Changed task or cohort manifest")
    keys = policy["primary"] + policy["extension"]
    if plan != "01":
        parent = read(bench / "eligible01.json")
        if (
            read(cohort).get("prior_sha256") != sha(bench / "cohort01.json")
            or policy["primary"] != parent["primary"] + parent["extension"]
            or any(policy["controls"].get(k) != v for k, v in parent["controls"].items())
        ):
            raise ValueError("Supplement would change the first cohort")
    if (
        not keys
        or len(set(keys)) != len(keys)
        or set(keys) != {k for k, v in policy["controls"].items() if v["eligible"]}
    ):
        raise ValueError("Incomplete or duplicate cohort")
    tasks = {task["instance_id"]: task for task in read(source)}
    ledger = Ledger(home / "accounting")
    first = None
    files = {}
    for key in keys:
        folder = home / "runs" / "paid" / group / key / arm
        recovery = folder.parents[2] / recovery_group / key / arm
        audit = {}
        if recovery_group and recovery.exists():
            audit = interruption(folder, recovery, ledger)
            folder = recovery
        files[key], signature = bind(folder, ledger, tasks[key], policy["controls"][key])
        files[key].update(audit)
        if first is not None and first != signature:
            raise ValueError(f"Mixed revisions in {arm}")
        first = signature
    record = {
        "arm": arm,
        "controls_sha256": sha(controls),
        "cohort_sha256": sha(cohort),
        "versions": first[0],
        "files": files,
    }
    reports = home / "reports"
    original = reports / f"{group}-frozen" / (arm + ".json")
    if plan != "01" and original.exists():
        previous = read(original)
        if previous["versions"] != record["versions"] or previous["files"] != {k: files[k] for k in policy["primary"]}:
            raise ValueError("Frozen artifacts changed in the first cohort")
    dest = original if plan == "01" else reports / f"{group}-frozen-{plan}" / (arm + ".json")
    if dest.exists():
        if read(dest) != record:
            raise ValueError(f"Frozen artifacts changed for {arm}")
    else:
        write(dest, record)
    return dest


def main(home: Path, arms: list[str], group: str = "h01", plan: str = "01", recovery_group: str = "") -> None:
    for arm in arms:
        dest = seal(home, arm, group=group, plan=plan, recovery_group=recovery_group)
        print(arm, len(read(dest)["files"]), sha(dest))


if __name__ == "__main__":
    typer.run(main)
