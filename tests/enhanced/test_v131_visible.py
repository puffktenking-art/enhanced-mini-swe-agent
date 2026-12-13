"""Synthetic metadata and visible statuses only. No container, model, or official data."""

import json
from pathlib import Path

import pytest

from experiments.v131.visible import _targets, compare, measure

ROW = {"instance_id": "toy__lib-3", "image": "sha256:" + "1" * 64, "base_commit": "a" * 40, "problem_statement": "toy"}
NODES = [f"tests/test_widget.py::test_run[{i}]" for i in range(32)]


@pytest.fixture
def history(tmp_path: Path) -> Path:
    common = {"targets": NODES, "instance_id": ROW["instance_id"], "sha256": "e" * 64}
    old = tmp_path / "runs/v11/visible-01" / ROW["instance_id"]
    new = tmp_path / "runs/v12/alternatives-01" / ROW["instance_id"]
    old.mkdir(parents=True)
    new.mkdir(parents=True)
    for file in ("plan.json", "summary.json"):
        (old / file).write_text(json.dumps(common), encoding="utf8")
    (new / "summary.json").write_text(
        json.dumps(ROW | {"targets": NODES, "draft_sha256": common["sha256"]}), encoding="utf8"
    )
    return tmp_path


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("split", "other"),
        ("instance_id", "../bad"),
        ("base_commit", "0" * 40),
        ("image", "sha256:" + "0" * 64),
        ("problem_statement", "changed"),
    ],
)
def test_plan_pins_identity_before_loading_nodes(history: Path, key: str, value: str):
    assert _targets(ROW, [ROW], history) == NODES
    with pytest.raises(ValueError, match="pinned"):
        _targets(ROW | {key: value}, [ROW], history)


@pytest.mark.parametrize(
    ("source", "field", "value"),
    [
        ("v11/visible-01", "targets", list(reversed(NODES))),
        ("v11/visible-01", "sha256", "d" * 64),
        ("v12/alternatives-01", "base_commit", "b" * 40),
        ("v12/alternatives-01", "image", "unexpected"),
        ("v12/alternatives-01", "targets", NODES[:-1]),
        ("v12/alternatives-01", "targets", NODES[:-1] + NODES[:1]),
        ("v12/alternatives-01", "targets", NODES[:-1] + ["../source.py::test_run"]),
    ],
)
def test_reject_visible_history_drift(history: Path, source: str, field: str, value: object):
    folder = history / "runs" / source / ROW["instance_id"]
    path = folder / "summary.json"
    path.write_text(json.dumps(json.loads(path.read_bytes()) | {field: value}), encoding="utf8")
    with pytest.raises(ValueError, match="targets changed"):
        _targets(ROW, [ROW], history)


def test_comparison_preserves_incumbent_and_requires_every_lost_base_pass():
    base = {"a": "passed", "b": "passed", "c": "skipped", "d": "failed", "e": "passed"}
    current = {"a": "failed", "b": "skipped", "c": "passed", "d": "error", "e": "passed"}
    partial = {"a": "passed", "b": "error", "c": "skipped", "d": "passed", "e": "passed"}
    assert compare(base, current, partial) == {"allowed": False, "regressions": ["b", "c"], "restored": ["a"]}
    assert compare(base, current, current) == {"allowed": False, "regressions": ["a", "b"], "restored": []}
    fixed = {"e": "passed", "d": "failed", "c": "passed", "b": "passed", "a": "passed"}
    assert compare(base, current, fixed) == {"allowed": True, "regressions": [], "restored": ["a", "b"]}
    assert compare(fixed, fixed, fixed) == {"allowed": True, "regressions": [], "restored": []}


def test_reject_missing_extra_unknown_and_empty_observations(tmp_path: Path):
    state = {"n": "passed"}
    for bad in ({}, {"other": "passed"}, {"n": "missing"}, {"n": "passed", "extra": "passed"}):
        with pytest.raises(ValueError, match="Inconsistent"):
            compare(state, bad, state)
        with pytest.raises(ValueError, match="Inconsistent"):
            compare(state, state, bad)
    with pytest.raises(ValueError, match="nonempty"):
        compare({}, {}, {})
    with pytest.raises(ValueError, match="nonempty"):
        compare({"": "passed"}, {"": "passed"}, {"": "passed"})
    with pytest.raises(ValueError, match="source patch"):
        measure(ROW, " \n", tmp_path / "out")
    assert not (tmp_path / "out").exists()
