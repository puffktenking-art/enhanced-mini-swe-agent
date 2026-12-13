"""Check evidence integrity with local files only. No engine or model is required."""

import json
from hashlib import sha256
from pathlib import Path

import pytest

from experiments.v11.visible import measure, replay, transitions

CASE = {"instance_id": "org__project-1", "base_commit": "b" * 40, "image": "sha256:" + "c" * 64}
PATCH = "candidate\n"
NODES = [f"tests/test_unit.py::test_x[{n}]" for n in range(4)]


def record() -> dict:
    return {
        "instance_id": CASE["instance_id"],
        "sha256": sha256(PATCH.encode()).hexdigest(),
        "targets": NODES,
        "base": dict(zip(NODES, ("passed", "failed", "passed", "skipped"), strict=True)),
        "draft": dict(zip(NODES, ("failed", "passed", "error", "passed"), strict=True)),
    }


def write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def saved(tmp_path: Path) -> Path:
    """A completed base and a second draft attempt after an interrupted first one."""
    folder = tmp_path / CASE["instance_id"]
    folder.mkdir()
    data = record()
    write(folder / "plan.json", {key: data[key] for key in ("instance_id", "sha256", "targets")})
    (folder / "draft").mkdir()
    (folder / "draft/pytest.log").write_bytes(b"interrupted")
    for label, name, patch in (("base", "base", ""), ("draft", "draft-02", PATCH)):
        attempt = folder / name
        attempt.mkdir()
        (attempt / "pytest.log").write_bytes(b"public repository evidence")
        write(attempt / "repository.json", {"tests": data[label], "returncode": 1, "log_truncated": False})
        fingerprint = sha256(json.dumps([CASE["image"], CASE["base_commit"], patch, NODES]).encode()).hexdigest()
        files = {p.name: sha256(p.read_bytes()).hexdigest() for p in attempt.iterdir()}
        write(folder / f"{label}.json", {"input": fingerprint, "folder": name, "files": files})
    return folder


def test_resume_preserves_partial_and_complete_attempts(saved: Path):
    original = {p: p.read_bytes() for p in saved.rglob("*") if p.is_file()}
    assert replay(CASE, PATCH, saved.parent) == record()
    summary = saved / "summary.json"
    assert json.loads(summary.read_bytes()) == record()
    # Reformatting an equivalent summary makes even a content-preserving rewrite detectable.
    write(summary, record())
    original[summary] = summary.read_bytes()
    assert replay(CASE, PATCH, saved.parent) == record()
    assert {p: p.read_bytes() for p in saved.rglob("*") if p.is_file()} == original


@pytest.mark.parametrize("file", ["base/pytest.log", "draft-02/repository.json", "summary.json"])
def test_changed_evidence_is_not_replaced(saved: Path, file: str):
    replay(CASE, PATCH, saved.parent)
    path = saved / file
    changed = b"changed" if file.endswith(".log") else b'{"tests": {}}'
    path.write_bytes(changed)
    with pytest.raises(ValueError):
        replay(CASE, PATCH, saved.parent)
    assert path.read_bytes() == changed


def test_reject_mismatched_patch_or_revision(saved: Path):
    with pytest.raises(ValueError, match="plan"):
        replay(CASE, PATCH + "different", saved.parent)
    with pytest.raises(ValueError, match="inputs"):
        replay(CASE | {"base_commit": "a" * 40}, PATCH, saved.parent)
    with pytest.raises(ValueError, match="inputs"):
        replay(CASE | {"image": "sha256:" + "d" * 64}, PATCH, saved.parent)
    assert not (saved / "summary.json").exists()


def test_existing_measurement_rejected_before_opening_a_sandbox(saved: Path):
    for name in ("draft", "base"):
        with pytest.raises(FileExistsError):
            measure(CASE, PATCH, NODES, saved / name)


def test_empty_or_unverified_nodes_are_never_reported_as_confirmed_transitions():
    assert transitions({"targets": [], "base": {}, "draft": {}}) == {}
    assert transitions(record()) == {
        ("passed", "failed"): 1,
        ("failed", "passed"): 1,
        ("passed", "error"): 1,
        ("skipped", "passed"): 1,
    }
    for invalid in ({"base": {}}, {"targets": NODES * 2}, {"draft": record()["draft"] | {NODES[0]: "PASSED"}}):
        with pytest.raises(ValueError):
            transitions(record() | invalid)
