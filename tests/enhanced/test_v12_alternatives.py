"""Check alternative selection, source identities and recovery without Docker or a live model."""

import json
from pathlib import Path

import pytest

from experiments.v12.alternatives import _fresh, _predictions, decision, digest, summarize, summary


def candidate() -> dict:
    return {
        "instance_id": "project__library-42",
        "admission": "unchanged",
        "current_tree": "1" * 40,
        "alternative_tree": "2" * 40,
        "alternative_sha256": digest(b"source\n"),
        "evidence_origin": "replayed",
        "base": {"a": "passed", "b": "failed"},
        "current": {"a": "failed", "b": "passed"},
        "visible": {"a": "passed", "b": "passed"},
        "probes": [{"kind": "issue", "name": "example", "base": "failed", "draft": "passed", "revision": "passed"}],
        "accepted": True,
        "reason": "visible_regression_fixed",
    }


def test_uses_frozen_choices_and_protects_each_pass():
    data = candidate()
    assert decision(data) == (True, "visible_regression_fixed")
    assert decision(data | {"visible": {"a": "passed", "b": "failed"}}) == (False, "visible_pass_lost")
    assert decision(data | {"visible": {"a": "passed"}}) == (False, "mismatched_targets")
    lost = data["probes"][0] | {"revision": "probe_error"}
    assert decision(data | {"probes": [lost]}) == (False, "draft_probe_lost")
    unknown = lost | {"draft": "probe_error", "revision": "passed"}
    assert decision(data | {"probes": [unknown], "current": data["visible"]}) == (False, "no_verified_gain")


def test_strip_only_eligible_source_and_reject_duplicate_tree():
    data = candidate() | {"admission": "source_only"}
    assert decision(data) == (True, "visible_regression_fixed")
    assert decision(data | {"alternative_tree": data["current_tree"]}) == (False, "same_tree")
    for mode in ("rejected", "empty"):
        assert decision(data | {"admission": mode, "visible": {}}) == (False, mode)


def test_summary_recomputes_decision_and_requires_admitted_bytes(tmp_path: Path):
    data = candidate()
    folder = tmp_path / data["instance_id"]
    folder.mkdir()
    report = folder / "summary.json"
    report.write_text(json.dumps(data), encoding="utf-8")
    patch = folder / "alternative.patch"
    patch.write_bytes(b"source\n")
    assert summary(folder) == data
    patch.write_bytes(b"different\n")
    with pytest.raises(ValueError, match="patch"):
        summary(folder)
    patch.write_bytes(b"source\n")
    report.write_text(json.dumps(data | {"accepted": False}), encoding="utf-8")
    with pytest.raises(ValueError, match="decision"):
        summary(folder)


def test_empty_inputs_remain_in_denominator(tmp_path: Path):
    data = candidate() | {
        "instance_id": "project__library-43",
        "admission": "empty",
        "alternative_tree": "",
        "alternative_sha256": digest(b""),
        "accepted": False,
        "reason": "empty",
        "evidence_origin": "none",
        "visible": {},
        "probes": [],
    }
    folder = tmp_path / data["instance_id"]
    folder.mkdir()
    (folder / "summary.json").write_text(json.dumps(data), encoding="utf-8")
    aggregate = summarize([candidate(), summary(folder)])
    assert aggregate["count"] == 2 and aggregate["accepted"] == [candidate()["instance_id"]]
    assert aggregate["admission"] == {"unchanged": 1, "empty": 1}
    with pytest.raises(ValueError, match="Duplicate"):
        summarize([data, data])
    (folder / "alternative.patch").write_bytes(b"forged")
    with pytest.raises(ValueError, match="inadmissible"):
        summary(folder)


def test_pinned_predictions_reject_duplicates_and_byte_changes(tmp_path: Path):
    file = tmp_path / "predictions.jsonl"
    lines = [json.dumps({"instance_id": str(i), "model_patch": "" if i == 0 else f"patch {i}\n"}) for i in range(23)]
    raw = "\n".join(lines).encode()
    file.write_bytes(raw)
    assert _predictions(file, digest(raw))["0"] == ""
    file.write_bytes(raw + b"\n")
    with pytest.raises(ValueError, match="Changed"):
        _predictions(file, digest(raw))
    duplicate = "\n".join(lines[:-1] + [lines[0]]).encode()
    file.write_bytes(duplicate)
    with pytest.raises(ValueError, match="one prediction"):
        _predictions(file, digest(duplicate))


def test_retry_keeps_interrupted_evidence(tmp_path: Path):
    initial = _fresh(tmp_path, "replay")
    (initial / "pytest.log").write_bytes(b"first attempt")
    retry = _fresh(tmp_path, "replay")
    assert retry.name == "replay-02" and list(retry.iterdir()) == []
    assert (initial / "pytest.log").read_bytes() == b"first attempt"
