import hashlib

import pytest
from b42_sources import read, sha, write
from b_budget import Ledger
from b_seal import PROTOCOL, seal


def prepare(home, key="org__project-10"):
    bench = home / "bench"
    folder = home / "runs" / "paid" / "h01" / key / "B-Trace"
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
        "arm": "B-Trace",
        "group": "h01",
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
    ident = f"h01/{key}/B-Trace"
    ticket = ledger.reserve(ident, 100000, "hash", 100000)
    ledger.finish(ticket, {"prompt_tokens": 20, "completion_tokens": 1})
    patch = folder / "prediction.patch"
    patch.write_bytes(b"")
    write(
        folder / "result.json",
        header | {"usage": ledger.summary(ident), "calls": 1, "patch_sha256": sha(patch), "patch_bytes": 0},
    )
    return folder


def test_empty_submission_counts_and_cannot_be_replaced(tmp_path):
    folder = prepare(tmp_path)
    dest = seal(tmp_path, "B-Trace")
    assert dest == seal(tmp_path, "B-Trace")
    frozen = sha(dest)
    write(folder / "trajectory.json", {"messages": [{"role": "exit"}]})
    with pytest.raises(ValueError, match="artifacts changed"):
        seal(tmp_path, "B-Trace")
    assert sha(dest) == frozen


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
