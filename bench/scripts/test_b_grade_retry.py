import pytest
from b42_sources import read, sha, write
from b_grade_retry import build_retry, reconcile


def record(folder, status, **overrides):
    data = {
        "instance_id": folder.parent.name,
        "image": "img",
        "base": "base",
        "patch_sha256": "patch",
        "script_sha256": "script",
        "status": status,
        "resolved": status == "resolved",
    } | overrides
    write(folder / "grade.json", data)
    if status in {"resolved", "unresolved"}:
        write(folder / "official.json", {"patch_successfully_applied": True, "resolved": data["resolved"]})
        (folder / "evaluation.log").write_text("trial", encoding="utf-8")


def test_offline_reconciliation_retains_failed_answers_and_raw_evidence(tmp_path):
    first, retry, out = (tmp_path / name for name in ("first", "repeat", "final"))
    key = "p__lib-27"
    for arm, result in [("old", "empty"), ("new", "invalid"), ("ref", "unresolved"), ("other", "infra")]:
        record(first / key / arm, result)
    with pytest.raises(ValueError, match="exactly"):
        reconcile(first, retry, out)
    record(retry / key / "other", "resolved")
    reconcile(first, retry, out)
    audit = read(out / "sources.json")
    assert len(audit) == 4
    for arm in ("old", "new", "ref"):
        assert sha(out / key / arm / "grade.json") == sha(first / key / arm / "grade.json")
    assert read(first / key / "other" / "grade.json")["status"] == "infra"
    assert read(out / key / "other" / "grade.json")["resolved"]
    assert (out / key / "other" / "evaluation.log").samefile(retry / key / "other" / "evaluation.log")
    assert audit[f"{key}/other"]["source"] == f"repeat/{key}/other"
    with pytest.raises(ValueError, match="fresh"):
        reconcile(first, retry, out)
    record(retry / key / "ref", "resolved")
    with pytest.raises(ValueError, match="exactly"):
        reconcile(first, retry, tmp_path / "replace")


@pytest.mark.parametrize(
    ("change", "different"),
    [
        ("image", "other-image"),
        ("patch_sha256", "other-patch"),
        ("script_sha256", "other-script"),
        ("base", "other-revision"),
        ("instance_id", "p__lib-2"),
        ("httpbin", {"digest": "changed"}),
    ],
)
def test_retry_must_match_original_input(tmp_path, change, different):
    name = "p__lib-1/arm"
    record(tmp_path / "original" / name, "infra")
    record(tmp_path / "retry" / name, "unresolved", **{change: different})
    with pytest.raises(ValueError, match="Changed grade inputs"):
        reconcile(tmp_path / "original", tmp_path / "retry", tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_inconclusive_retries_and_contradictory_official_reports_are_rejected(tmp_path):
    original, retry, out = (tmp_path / name for name in ("first", "repeat", "final"))
    name = "p__lib-2/arm"
    record(original / name, "infra")
    for status in ("infra", "empty", "invalid"):
        record(retry / name, status)
        with pytest.raises(ValueError, match="Incomplete grade"):
            reconcile(original, retry, out)
    record(retry / name, "resolved")
    write(retry / name / "official.json", {"patch_successfully_applied": True, "resolved": False})
    with pytest.raises(ValueError, match="Inconsistent"):
        reconcile(original, retry, out)
    assert not out.exists()


def test_extra_build_time_requires_matched_inputs_and_no_test_start(tmp_path):
    folder = tmp_path / "first" / "p__lib-3" / "arm"
    record(folder, "infra")
    script = ": '>>>>> Start Test Output'"
    identity = read(folder / "grade.json")
    log = folder / "evaluation.log"
    log.write_text("compiling extensions", encoding="utf-8")
    info = build_retry(folder, identity, script)
    assert info == {"previous_sha256": sha(folder / "grade.json"), "timeout_seconds": 900}
    with pytest.raises(ValueError, match="identical"):
        build_retry(folder, identity | {"image": "other"}, script)
    with pytest.raises(ValueError, match="identical"):
        build_retry(folder, identity, "unknown boundaries")
    for value in ("", ">>>>> Start Test Output\nFAILED"):
        log.write_text(value, encoding="utf-8")
        with pytest.raises(ValueError, match="evidence"):
            build_retry(folder, identity, script)
    record(folder, "unresolved")
    with pytest.raises(ValueError, match="identical"):
        build_retry(folder, identity, script)


def test_reconciliation_binds_the_original_build_failure(tmp_path):
    first, retry, out = (tmp_path / name for name in ("first", "repeat", "final"))
    name = "p__lib-4/arm"
    record(first / name, "infra")
    record(retry / name, "unresolved", build_retry={"previous_sha256": "wrong"})
    with pytest.raises(ValueError, match="provenance"):
        reconcile(first, retry, out)
    record(retry / name, "unresolved", build_retry={"previous_sha256": sha(first / name / "grade.json")})
    reconcile(first, retry, out)
    assert not read(out / name / "grade.json")["resolved"]
