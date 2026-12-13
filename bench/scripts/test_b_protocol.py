import pytest
from b42_sources import write
from b_protocol import freeze, make_cohorts


def inputs():
    return [
        dict(
            repo=r,
            instance_id=r + str(i),
            image_id="image",
            image="ref",
            sha256="sha",
            base_commit=str(i // 2),
            problem_statement="reported behavior",
        )
        for r, n in (("a", 5), ("b", 2), ("c", 3))
        for i in range(n)
    ]


def test_stratification_is_order_independent_without_duplicate_commits():
    items = inputs()
    plan = make_cohorts(items)
    assert make_cohorts(items[::-1]) == plan
    assert [x["repo"] for x in plan["primary"]] == ["a", "b", "c"]
    assert [x["repo"] for x in plan["extension"]] == ["a", "c"]
    assert len({(x["repo"], x["base_commit"]) for x in plan["primary"] + plan["extension"]}) == 5
    for bad in [[], items + items[:1], [items[0] | {"patch": "leak"}]]:
        with pytest.raises(ValueError):
            make_cohorts(bad)


def test_freeze_includes_input_fingerprint(tmp_path):
    src, dest = tmp_path / "src.json", tmp_path / "cohort.json"
    tasks = inputs()
    write(src, tasks)
    assert freeze(src, dest) == freeze(src, dest)
    tasks[0]["problem_statement"] = "changed"
    write(src, tasks)
    with pytest.raises(ValueError, match="frozen"):
        freeze(src, dest)


def test_supplement_keeps_the_original_and_draws_distinct_revisions_in_rounds(tmp_path):
    src, first, joint = tmp_path / "tasks", tmp_path / "first", tmp_path / "joint"
    rows = [
        inputs()[0] | {"repo": r, "instance_id": f"{r}-{i}", "base_commit": str(i // 2)}
        for r in "abc"
        for i in range(10)
    ]
    write(src, rows)
    original = freeze(src, first)
    result = freeze(src, joint, prior=first, extra=4)
    assert result["primary"] == original["primary"] + original["extension"]
    added = result["extension"]
    assert len(added) == 4 and len({r["repo"] for r in added[:3]}) == 3
    assert len({(r["repo"], r["base_commit"]) for r in result["primary"] + added}) == 10
    assert freeze(src, first) == original and freeze(src, joint, prior=first, extra=4) == result
    with pytest.raises(ValueError, match="Insufficient"):
        freeze(src, joint, prior=first, extra=20)
    write(first, original | {"primary": []})
    with pytest.raises(ValueError, match="unchanged"):
        freeze(src, joint, prior=first, extra=4)
