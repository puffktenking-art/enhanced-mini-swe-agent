import json

import pytest
from stage_team import A_REV, C_REV, JOINT_B, LEGACY_C, ROOT, stage

pytestmark = pytest.mark.skipif(not (ROOT / ".git").exists(), reason="Requires a Git checkout of the team branch")
MODULES = "src/minisweagent/enhanced"


def test_joint_profiles_keep_agent_and_guidance_identical(tmp_path):
    old, new = tmp_path / "original", tmp_path / "current"
    assert stage(old, profile="ABC-Guide") == {"b": JOINT_B, "c": LEGACY_C, "a": A_REV}
    assert stage(new, profile="ABC-Guide-Preview") == {"b": JOINT_B, "c": C_REV, "a": A_REV}
    for file in ("bench/scripts/b_trial.py", "bench/scripts/b_abc.py", f"{MODULES}/issue/parser.py"):
        assert (old / file).read_bytes() == (new / file).read_bytes()
    assert not (old / MODULES / "patch/preview.py").exists()
    assert (new / MODULES / "patch/preview.py").is_file()
    assert (old / MODULES / "patch/mini_agent.py").read_bytes() != (new / MODULES / "patch/mini_agent.py").read_bytes()
    assert sorted(p.name for p in (new / "experiments/v7").glob("*.py")) == ["gate.py"]


def test_standalone_and_bc_exports_exclude_other_components(tmp_path):
    for name, c in [("b", None), ("bc", LEGACY_C)]:
        target = tmp_path / name
        meta = stage(target, c=c)
        assert meta == json.loads((target / "team.json").read_text(encoding="utf8"))
        assert "a" not in meta and not (target / MODULES / "issue").exists()
        assert (target / MODULES / "patch/mini_agent.py").is_file() == bool(c)
        assert not (target / MODULES / "patch/preview.py").exists()
        with pytest.raises(FileExistsError):
            stage(target, c=c)


def test_profiles_reject_ambiguous_or_unsafe_inputs(tmp_path):
    target = tmp_path / "conflict"
    with pytest.raises(ValueError, match="profile"):
        stage(target, profile="ABC-Guide", c=C_REV)
    with pytest.raises(ValueError, match="requires C"):
        stage(target, c=None, a=A_REV)
    with pytest.raises(ValueError, match="commit hash"):
        stage(target, b="origin/main")
    with pytest.raises(ValueError, match="external"):
        stage(ROOT / "local-output")
    assert not target.exists()
