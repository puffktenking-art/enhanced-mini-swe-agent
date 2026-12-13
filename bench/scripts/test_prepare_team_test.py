import hashlib

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from b42_sources import read
from prepare_team_test import ROSTER, match_public


def test_roster_has_only_pins_for_the_twenty_unique_test_revisions():
    plan = read(ROSTER)
    assert (len(plan["primary"]), len(plan["extension"])) == (16, 4)
    rows = plan["primary"] + plan["extension"]
    assert len({r["instance_id"] for r in rows}) == len({r["base_commit"] for r in rows}) == 20
    for row in rows:
        assert set(row) == {"instance_id", "repo", "base_commit", "image_id", "sha256", "issue_sha256"}
        assert row["image_id"].startswith("sha256:") and len(row["image_id"]) == 71


def test_fifty_task_roster_preserves_all_original_pins_and_uses_only_public_fields():
    original = read(ROSTER)
    larger = read(ROSTER.with_name("team_test50.json"))
    assert set(larger) == {"seed", "primary", "extension"}
    assert larger["seed"] == original["seed"]
    assert larger["primary"] == original["primary"] + original["extension"]
    rows = larger["primary"] + larger["extension"]
    assert len(rows) == len({r["instance_id"] for r in rows}) == len({r["base_commit"] for r in rows}) == 50
    for row in larger["extension"]:
        assert set(row) == set(larger["primary"][0])
        assert len(row["sha256"]) == len(row["issue_sha256"]) == 64
        assert row["image_id"].startswith("sha256:") and len(row["image_id"]) == 71


def test_public_input_ignores_labels_and_preserves_fixed_order(tmp_path):
    parquet = tmp_path / "public.parquet"
    row = {"instance_id": "org__lib-1", "repo": "org/lib", "base_commit": "a" * 40, "problem_statement": "an issue"}
    other = row | {"instance_id": "org__lib-2", "base_commit": "b" * 40}
    pin = {"issue_sha256": hashlib.sha256(b"an issue").hexdigest(), "repo": "org/lib"}
    first = pin | {"instance_id": row["instance_id"], "base_commit": row["base_commit"]}
    second = pin | {"instance_id": other["instance_id"], "base_commit": other["base_commit"]}
    plan = {"primary": [second], "extension": [first]}
    pq.write_table(
        pa.Table.from_pylist([r | {"patch": "private", "test_patch": "held out"} for r in [row, other]]), parquet
    )
    assert match_public(parquet, plan) == [other, row]
    with pytest.raises(ValueError, match="distinct"):
        match_public(parquet, plan | {"extension": [second]})
    for key in ["repo", "base_commit", "issue_sha256"]:
        with pytest.raises(ValueError, match="changed"):
            match_public(parquet, plan | {"primary": [second | {key: "drift"}]})
    pq.write_table(pa.Table.from_pylist([row, row]), parquet)
    with pytest.raises(ValueError, match="Missing or repeated"):
        match_public(parquet, plan)
