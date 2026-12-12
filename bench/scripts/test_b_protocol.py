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
