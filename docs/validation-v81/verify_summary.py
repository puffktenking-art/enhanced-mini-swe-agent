"""Recount the published tables offline with Python 3.11. No credentials or external dependencies."""

import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

BASE = Path(__file__).resolve().parent
VERSIONS = ("draft", "v7", "v8", "v81")
STAGES = ("base", *VERSIONS)
FAMILIES = {"blind": (23, 77), "transfer": (9, 18)}
EXPLORATORY = {
    "test_modpath_recognises_a_file_inside_an_implicit_subpackage",
    "test_private_golden_search_nonzero_singleton_intervals",
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def rows(name):
    with (BASE / name).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def measures(items, stages):
    output = {}
    for stage in stages:
        grouped = defaultdict(list)
        totals = Counter()
        for item in items:
            outcome = item[stage]
            require(outcome in ("pass", "exception", "assertion", "no_assert", "empty"), "Unaccounted status")
            totals[outcome] += 1
            grouped[item["instance_id"]].append(outcome)
        output[stage] = {
            "pass": totals["pass"],
            "failed": totals["exception"] + totals["assertion"],
            "uncertain": totals["no_assert"],
            "no_patch": totals["empty"],
            "total": len(items),
            "all_checks_passed": sum(set(out) == {"pass"} for out in grouped.values()),
            "issues": len(grouped),
        }
    return output


def recount(cases, tests):
    indexed = {r["instance_id"]: r for r in cases}
    require(len(indexed) == len(cases) == 23, "Duplicate or missing issue")
    official = {}
    for stage in VERSIONS:
        flags = Counter(r[stage + "_official"] for r in cases)
        require(set(flags) <= {"resolved", "unresolved", "empty_patch"}, "Unknown official status")
        official[stage] = dict(flags)
    groups = {f: [t for t in tests if t["family"] == f] for f in FAMILIES}
    require(len(tests) == sum(size for _, size in FAMILIES.values()), "Wrong number of tests")
    delta = {i for i, r in indexed.items() if r["v7_official"] != "resolved"}
    require(delta == {i for i, r in indexed.items() if r["v7_sha256"] != r["v81_sha256"]}, "Changed group mismatch")
    for name, (n, count) in FAMILIES.items():
        part = groups[name]
        require(len(part) == len({(r["instance_id"], r["test"]) for r in part}) == count, "Wrong test set")
        subjects = {r["instance_id"] for r in part}
        require(len(subjects) == n and subjects == (delta if name == "transfer" else set(indexed)), "Wrong issue set")
        for iid in subjects:
            own = [r for r in part if r["instance_id"] == iid]
            if name == "blind":
                require(sum(r["test"].startswith("test_control_") for r in own) == 1, "Control missing")
            else:
                require(len(own) == 2 and all(not r["draft"] for r in own), "Transfer group unexpected")
            for stage in STAGES if name == "blind" else ("base", "v7", "v8", "v81"):
                valid = sum(r[stage] == "pass" for r in own)
                require(indexed[iid][f"{name}_{stage}"] == f"{valid} of {len(own)}", "Per-case tally mismatch")
    require(all(not (r["v81"] == "empty" or r["v7"] == "empty") for r in tests), "Missing predictions")
    a = groups["blind"]
    b = groups["transfer"]
    resolved_first = [r for r in cases if r["draft_official"] == "resolved"]
    missed = [r for r in cases if r["draft_official"] == "unresolved"]
    return {
        "official_dev": official,
        "blind_all": measures(a, STAGES),
        "blind_excluding_auxiliary": measures([r for r in a if r["test"] not in EXPLORATORY], STAGES),
        "blind_changed_nine": measures([r for r in a if r["instance_id"] in delta], STAGES),
        "blind_existing_passes": measures([r for r in a if r["base"] == "pass"], STAGES),
        "blind_original_failures": measures([r for r in a if r["base"] != "pass"], STAGES),
        "transfer": measures(b, ("base", "v7", "v8", "v81")),
        "draft_detection": {
            "nonempty_unresolved": len(missed),
            "repository_detected": sum(r["trigger"] in ("repo", "both") for r in missed),
            "combined_detected": sum(r["trigger"] in ("repo", "public", "both") for r in missed),
            "resolved_flagged": sum(r["trigger"] in ("repo", "public", "both") for r in resolved_first),
        },
    }


def main():
    expected = json.loads((BASE / "summary.json").read_bytes())
    require(expected["split"] == "dev", "Expected dev-only validation")
    for file in ["checks.csv", "cases.csv"]:
        require(
            hashlib.sha256((BASE / file).read_bytes()).hexdigest() == expected["tables_sha256"][file], "Table changed"
        )
    measured = recount(rows("cases.csv"), rows("checks.csv"))
    require(measured == expected["metrics"], "Mismatched summary")
    print("Verified exported table counts and SHA-256 hashes. No scoring or model calls.")
    for stage in VERSIONS:
        print(stage, measured["official_dev"][stage], measured["blind_all"][stage])


if __name__ == "__main__":
    main()
