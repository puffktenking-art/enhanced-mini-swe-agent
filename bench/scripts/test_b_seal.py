import hashlib

import pytest
from b42_sources import read, sha, write
from b_budget import Ledger
from b_seal import PROTOCOL, seal


def prepare(home, key="org__project-10", arm="B-Trace", group="h01"):
    bench = home / "bench"
    folder = home / "runs" / "paid" / group / key / arm
    task = {"instance_id": key, "problem_statement": "example", "base_commit": "a", "image_id": "img"}
    source = bench / "holdout01" / "tasks.json"
    write(source, [task])
    cohort = bench / "cohort01.json"
    write(cohort, {"manifest_sha256": sha(source)})
    control = {"instance_id": key, "base": "a", "image": "img", "eligible": True}
    write(
        bench / "eligible01.json",
        {"cohort_sha256": sha(cohort), "primary": [key], "extension": [], "controls": {key: control}},
    )
    header = PROTOCOL | {
        "instance_id": key,
        "arm": arm,
        "group": group,
        "split": "holdout01",
        "pin": {"digest": "img"},
        "revision": "a",
        "issue_sha256": hashlib.sha256(b"example").hexdigest(),
        "versions": {"b": "frozen"},
        "driver_sha256": "code",
    }
    write(folder / "manifest.json", header)
    write(folder / "trajectory.json", {"messages": []})
    ledger = Ledger(home / "accounting")
    ident = f"{group}/{key}/{arm}"
    ticket = ledger.reserve(ident, 100000, "hash", 100000)
    ledger.finish(ticket, {"prompt_tokens": 20, "completion_tokens": 1})
    patch = folder / "prediction.patch"
    patch.write_bytes(b"")
    write(
        folder / "result.json",
        header | {"usage": ledger.summary(ident), "calls": 1, "patch_sha256": sha(patch), "patch_bytes": 0},
    )
    return folder


def test_recovery_preserves_interrupted_spend_and_rejects_changed_inputs(tmp_path):
    other = prepare(tmp_path, group="h01i")
    original = other.parents[2] / "h01" / other.parent.name / other.name
    manifest = read(other / "manifest.json") | {"group": "h01"}
    write(original / "manifest.json", manifest | {"driver_sha256": "new"})
    ledger = Ledger(tmp_path / "accounting")
    ident = f"h01/{other.parent.name}/{other.name}"
    ledger.reserve(ident, 50000, "hash", 100000)
    error = {"reason": "Request did not complete. Reservation retained.", "usage": ledger.summary(ident)}
    write(original / "error.json", error)
    with pytest.raises(ValueError, match="original protocol"):
        seal(tmp_path, other.name, recovery_group="h01i")
    write(original / "manifest.json", manifest)
    write(original / "error.json", error | {"usage": {}})
    with pytest.raises(ValueError, match="reservation"):
        seal(tmp_path, other.name, recovery_group="h01i")
    write(original / "error.json", error)
    record = read(seal(tmp_path, other.name, recovery_group="h01i"))["files"][other.parent.name]
    assert record["recovery_group"] == "h01i" and record["interrupted_usage"] == error["usage"]
    assert record["original"]["error.json"] == sha(original / "error.json")
    assert record["prediction.patch"] == sha(other / "prediction.patch")


def test_completed_empty_patch_blocks_recovery(tmp_path):
    folder = prepare(tmp_path)
    prepare(tmp_path, group="h01i")
    with pytest.raises(ValueError, match="existing prediction"):
        seal(tmp_path, folder.name, recovery_group="h01i")


def test_abc_requires_matching_issue_and_final_review(tmp_path):
    folder = prepare(tmp_path, arm="ABC-Check")
    header = read(folder / "manifest.json")
    header["versions"].update(a="v8", c="v4")
    write(folder / "manifest.json", header)
    patch = folder / "prediction.patch"
    patch.write_bytes(b"candidate")
    report = (
        read(folder / "result.json")
        | header
        | {
            "patch_sha256": sha(patch),
            "patch_bytes": len(patch.read_bytes()),
            "c": {
                "submitted_sha256": sha(patch),
                "aligned": True,
                "feedback": {"preview": False, "review": False, "separate_checks": False},
            },
            "a": {
                "aligned": False,
                "cue_shown": False,
                "model_calls": 0,
                "submitted_sha256": sha(patch),
                "issue_sha256": header["issue_sha256"],
                "reviews": [{"candidate": sha(patch)}],
            },
        }
    )
    for error in [{"issue_sha256": "different"}, {"reviews": [{"candidate": "stale"}]}, {"model_calls": 1}]:
        write(folder / "result.json", report | {"a": report["a"] | error})
        with pytest.raises(ValueError, match="A review"):
            seal(tmp_path, "ABC-Check")
    write(folder / "result.json", report)
    assert read(seal(tmp_path, "ABC-Check"))["versions"] == header["versions"]


def test_empty_submission_counts_and_cannot_be_replaced(tmp_path):
    folder = prepare(tmp_path)
    dest = seal(tmp_path, "B-Trace")
    assert dest == seal(tmp_path, "B-Trace")
    frozen = sha(dest)
    write(folder / "trajectory.json", {"messages": [{"role": "exit"}]})
    with pytest.raises(ValueError, match="artifacts changed"):
        seal(tmp_path, "B-Trace")
    assert sha(dest) == frozen


def test_supplement_cannot_replace_original_predictions_or_change_eligibility(tmp_path):
    folder = prepare(tmp_path)
    original = seal(tmp_path, "B-Trace")
    d = tmp_path / "bench"
    write(d / "cohort02.json", read(d / "cohort01.json") | {"prior_sha256": sha(d / "cohort01.json")})
    extra = read(d / "eligible01.json") | {"cohort_sha256": sha(d / "cohort02.json")}
    write(d / "eligible02.json", extra)
    assert seal(tmp_path, "B-Trace", plan="02") != original
    write(folder / "trajectory.json", {"replaced": True})
    with pytest.raises(ValueError, match="Frozen artifacts"):
        seal(tmp_path, "B-Trace", plan="02")
    write(d / "eligible02.json", extra | {"primary": []})
    with pytest.raises(ValueError, match="change the first cohort"):
        seal(tmp_path, "B-Trace", plan="02")


@pytest.mark.parametrize(
    ("mutation", "error"),
    [
        ({"calls": 2}, "usage"),
        ({"step_limit": 50}, "Manifest"),
        ({"pin": {"digest": "new"}}, "Manifest"),
        ({"patch_bytes": 1}, "Prediction"),
    ],
)
def test_unpaired_or_changed_run_cannot_be_sealed(tmp_path, mutation, error):
    result = prepare(tmp_path) / "result.json"
    write(result, read(result) | mutation)
    with pytest.raises(ValueError, match=error):
        seal(tmp_path, "B-Trace")
    assert not (tmp_path / "reports" / "h01-frozen").exists()
