import pytest
from b42_sources import write
from b_compare import calibrated, first_evidence, measure, score_root, split_extension, summarize


def test_disjoint_scores_require_one_original_grade_per_pair(tmp_path):
    first, later = tmp_path / "old", tmp_path / "new"
    for folder, arm in [(first, "mini"), (later, "BC-Guard")]:
        write(folder / "case" / arm / "grade.json", {"status": "unresolved"})
    assert score_root([first, later], "case", "BC-Guard") == later
    assert score_root([first, later], "case", "mini") == first
    with pytest.raises(ValueError, match="found 0"):
        score_root([first, later], "case", "missing")
    write(later / "case/mini/grade.json", {"status": "resolved"})
    with pytest.raises(ValueError, match="found 2"):
        score_root([first, later], "case", "mini")


def test_extension_preserves_even_excluded_previous_controls():
    old = {
        "primary": ["a"],
        "extension": ["b"],
        "controls": {"a": {"eligible": True}, "b": {"eligible": True}, "bad": {"eligible": False}},
    }
    report = {
        "primary": ["a"],
        "extension": ["b", "x", "y"],
        "controls": old["controls"] | {"x": {"eligible": True}, "y": {"eligible": True}},
    }
    split = split_extension(report, old)
    assert split["primary"] == ["a", "b"] and split["extension"] == ["x", "y"]
    assert report["extension"] == ["b", "x", "y"]
    with pytest.raises(ValueError, match="complete preselected"):
        calibrated(split, ["x"], "x", {})
    for change in (
        {"extension": ["b", "x"]},
        {"extension": ["b", "x", "y", "y"]},
        {"extension": ["x", "b", "y"]},
        {"controls": report["controls"] | {"a": {"eligible": True, "base": "changed"}}},
        {"controls": {k: v for k, v in report["controls"].items() if k != "bad"}},
    ):
        with pytest.raises(ValueError, match="Extension changed"):
            split_extension(report | change, old)


def test_tool_observation_is_distinct_from_the_issued_search():
    events = [
        (1, "grep 'def compute(' library/math.py", ""),
        (2, "cat other.py", "def compute(): pass"),
        (3, "sed -n '10,20p' /testbed/library/math.py", "10 def compute(x):\n    return x"),
    ]
    scores = first_evidence(events, ["library/math.py"], [("library/math.py", "Math.compute", 10)])
    assert scores == {"file_turn": 1, "function_turn": 3, "function_eligible": True}
    assert first_evidence([(1, "cat library/math.pyc", "def compute()")], ["library/math.py"], [])["file_turn"] is None


def test_usage_is_inclusive_and_real_outcomes_are_paired():
    rows = []
    for key, statuses in [
        ("i1", ("resolved", "empty")),
        ("i2", ("unresolved", "resolved")),
        ("i3", ("empty", "resolved")),
    ]:
        for arm, status in zip(["mini", "B"], statuses, strict=True):
            result = dict(
                instance_id=key,
                arm=arm,
                group="d",
                calls=2,
                elapsed=2,
                exit="sample",
                patch_sha256="diff",
                pin={"digest": "digest"},
                revision="base",
                versions={"b": "hash"},
                usage={"requests": {"charged": 2}, "input_tokens": 4, "charged_usd": 0.03},
            )
            if arm == "B":
                result["b46"] = {
                    "probe_usage": {"requests": {"charged": 1}, "charged_usd": 0.003},
                    "verification_status": "pass",
                }
            rows.append(measure(result, {"status": status}))
    report = summarize(rows, ["mini", "B"])
    assert report["B"]["usd"] == 0.099 and report["B"]["mean_calls"] == 3
    assert report["B"]["visible_false_positive"] == 1 and report["B"]["resolved"] == 2
    assert report["B"]["against"]["mini"] == {
        "wins": 2,
        "losses": 1,
        "ties": 0,
        "exact_two_sided_p": 1,
        "relative_cost": 1.1,
    }


def test_c_options_and_a_controls_are_bound_to_the_observed_revision():
    run = dict(
        instance_id="example",
        group="dev",
        arm="BC-Preview",
        revision="r",
        versions={"b": "b", "c": "c"},
        calls=1,
        elapsed=3,
        exit="submitted",
        patch_sha256="p",
        patch_bytes=5,
        pin={"digest": "img"},
        issue_sha256="i",
        usage={"charged_usd": 0.01},
        c={
            "submitted_sha256": "p",
            "aligned": True,
            "feedback": {"preview": True, "separate_checks": True, "review": False},
        },
    )
    grade = {"status": "resolved"}
    with pytest.raises(ValueError, match="C settings"):
        measure(run, grade)
    run["c"]["feedback"]["review"] = True
    assert measure(run, grade)["preview_enabled"] == 1
    run.update(
        arm="ABC-Check-Preview",
        versions={"a": "a", "b": "b", "c": "c"},
        a={
            "issue_sha256": "i",
            "submitted_sha256": "p",
            "model_calls": 0,
            "aligned": False,
            "cue_shown": False,
            "original_passed": 1,
            "control": {"check": "selected"},
            "reviews": [{"candidate": "p", "corrected": False}],
        },
    )
    run["c"]["checks"] = {"a_control": {"id": "other", "original": "PASSED", "current": "PASSED"}}
    with pytest.raises(ValueError, match="selected control"):
        measure(run, grade)
    run["c"]["checks"]["a_control"]["id"] = "selected"
    assert summarize([measure(run, grade)], [run["arm"]])[run["arm"]]["joint"]["a_paired"] == 1
    run["c"]["checks"]["a_control"]["current"] = "UNAVAILABLE"
    row = measure(run, grade)
    assert row["a_selected"] and not row["a_paired"]
    with pytest.raises(ValueError, match="C settings"):
        measure(run | {"arm": "ABC-Check"}, grade)
    run["arm"] = "ABC-Guide-Preview"
    with pytest.raises(ValueError, match="A mode"):
        measure(run, grade)
    run["a"].update(aligned=True, cue_shown=True)
    assert measure(run, grade)["a_cue"] == 1
    from b_seal import LEGACY_C

    run["versions"]["c"] = LEGACY_C
    with pytest.raises(ValueError, match="legacy C"):
        measure(run, grade)
    run["c"]["feedback"] = {"automatic_checks": True}
    run["arm"] = "ABC-Guide"
    assert measure(run, grade)["a_cue"] and not measure(run, grade)["preview_enabled"]
    run["versions"]["c"] = "newer"
    with pytest.raises(ValueError, match="C settings"):
        measure(run, grade)


def test_reject_a_cherry_picked_or_mismatched_grade():
    controls = {
        "primary": ["one", "two"],
        "extension": ["three"],
        "controls": {
            "one": {"eligible": True, "instance_id": "one", "script_sha256": "eval", "image": "img", "base": "base"}
        },
    }
    grade = {"instance_id": "one", "script_sha256": "eval", "image": "img", "base": "base"}
    calibrated(controls, ["one", "two", "three"], "one", grade)
    with pytest.raises(ValueError, match="complete"):
        calibrated(controls, ["one"], "one", grade)
    with pytest.raises(ValueError, match="Uncalibrated"):
        calibrated(controls, ["one", "two"], "one", grade | {"script_sha256": "different"})


def test_reject_other_c_snapshot():
    with pytest.raises(ValueError, match="snapshot"):
        measure({"c": {"submitted_sha256": "other"}, "patch_sha256": "actual"}, {})
