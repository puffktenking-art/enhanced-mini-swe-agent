import hashlib
from pathlib import Path

import pytest
from b42_sources import write
from b_calibration import qualify, select

TASK = {"instance_id": "toy-1", "base_commit": "rev", "image_id": "sha256:one"}
ORIGINAL = {
    "instance_id": "toy-1",
    "base": "rev",
    "image": "sha256:one",
    "script_sha256": "v",
    "patch_sha256": hashlib.sha256(b"").hexdigest(),
    "status": "unresolved",
}
REFERENCE = ORIGINAL | {"patch_sha256": "reference", "status": "resolved"}


@pytest.mark.parametrize(
    ("original", "reference", "eligible"),
    [
        ("unresolved", "resolved", True),
        ("resolved", "resolved", False),
        ("unresolved", "unresolved", False),
        ("infra", "resolved", False),
    ],
)
def test_distinguishing_controls(original, reference, eligible):
    assert qualify(TASK, ORIGINAL | {"status": original}, REFERENCE | {"status": reference})["eligible"] is eligible


@pytest.mark.parametrize("field", ["image", "instance_id", "base", "script_sha256", "httpbin"])
def test_require_matching_inputs(field):
    with pytest.raises(ValueError):
        qualify(TASK, ORIGINAL, REFERENCE | {field: "different"})


def test_no_silent_fallback_or_reselection(tmp_path: Path):
    plan = tmp_path / "plan.json"
    target = tmp_path / "result.json"
    write(plan, {"primary": [TASK], "extension": []})
    root = tmp_path / "initial" / "toy-1"
    write(root / "original" / "grade.json", ORIGINAL)
    write(root / "reference" / "grade.json", REFERENCE)
    assert select(plan, target, [root.parent])["primary"] == ["toy-1"]
    latest = tmp_path / "later" / "toy-1"
    write(latest / "original" / "grade.json", ORIGINAL | {"status": "resolved"})
    write(latest / "reference" / "grade.json", REFERENCE)
    with pytest.raises(ValueError, match="Frozen"):
        select(plan, target, [latest.parent, root.parent])
