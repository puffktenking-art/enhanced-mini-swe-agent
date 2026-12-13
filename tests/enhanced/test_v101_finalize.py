"""Check the final handoff using synthetic, development-only snapshots."""

import ast
import json
import subprocess
from pathlib import Path

import pytest

from experiments.v10.score import HARNESS, Run, digest, encode, freeze_run, verify
from experiments.v101 import finalize
from experiments.v101.score import harness, verify_projection
from minisweagent.enhanced import v101
from minisweagent.environments.local import LocalEnvironment


def test_admission(tmp_path: Path):
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=tmp_path, capture_output=True, check=True).stdout.decode()

    git("init", "-q")
    for name in ("core.py", "test_core.py"):
        (tmp_path / name).write_bytes(b"value = 1\n")
    git("add", "core.py", "test_core.py")
    git("-c", "user.name=dev", "-c", "user.email=dev@example.invalid", "commit", "-qm", "base")
    head = git("rev-parse", "HEAD").strip()
    env = LocalEnvironment(cwd=str(tmp_path))
    for name in ("core.py", "test_core.py"):
        (tmp_path / name).write_bytes(b"value = 2\n")
    mixed, pure = git("diff", "HEAD"), git("diff", "HEAD", "--", "core.py")
    assert v101.admit(env, mixed, origin="explicit", expected_head=head) == ("source_only", pure)
    assert v101.admit(env, mixed, origin="checkpoint", expected_head=head) == ("rejected", "")
    assert v101.admit(env, pure, origin="checkpoint", expected_head=head) == ("unchanged", pure)
    assert git("diff", "HEAD") == mixed


def test_no_invention():
    assert v101.admit(None, "", origin="empty", expected_head="a" * 40) == ("empty", "")
    with pytest.raises(ValueError):
        v101.admit(None, "x", origin="empty", expected_head="a" * 40)


@pytest.fixture
def bundle(tmp_path: Path):
    rows = [dict(instance_id=f"sample__pkg-{i}", base_commit=f"{i:040x}", image=f"sha256:{i:064x}") for i in range(23)]
    public = tmp_path / "dev-public.json"
    public.write_bytes(json.dumps(rows).encode())
    src = Run(tmp_path, "dev-raw", digest(public.read_bytes()))
    dst = Run(tmp_path, "dev-source", src.public_digest)
    for i, row in enumerate(rows):
        folder = src.directory / src.name / row["instance_id"]
        folder.mkdir(parents=True)
        patch = [b"", b"both", b"bad", b"checkpoint", b"both"][i] if i < 5 else b"src"
        origin = "empty" if not patch else ("checkpoint" if i in (3, 4) else "explicit")
        result = row | dict(
            sha256=digest(patch), origin=origin, exit_status="Submitted", calls=3, cost_usd=0.01, seconds=1.5
        )
        (folder / "candidate.patch").write_bytes(patch)
        (folder / "result.json").write_bytes(encode(result))
    freeze_run(src)
    return src, dst, rows


def test_verify_projection_detects_substitution(bundle):
    src, dst, _ = bundle
    raw = verify(src)
    folder = dst.directory / dst.name
    for record in raw["cases"]:
        child = folder / record["instance_id"]
        child.mkdir(parents=True)
        (child / "candidate.patch").write_bytes((src.frozen / child.name / "candidate.patch").read_bytes())
        (child / "result.json").write_bytes(encode(record))
    clean = freeze_run(dst)
    audit = {
        "source": src.name,
        "target": dst.name,
        "source_predictions_sha256": raw["sha256"],
        "predictions_sha256": clean["sha256"],
        "cases": [r | {"raw_sha256": r["sha256"]} for r in raw["cases"]],
    }
    path = folder / "source-audit.json"
    path.write_bytes(encode(audit))
    verify_projection(dst)
    audit["cases"][3]["sha256"] = "other"
    path.write_bytes(encode(audit))
    with pytest.raises(ValueError, match="Mismatched"):
        verify_projection(dst)
    with pytest.raises(FileExistsError):
        finalize.finalize(src, dst, 1)


def test_changed_input_cannot_publish(bundle):
    src, dst, rows = bundle
    record = verify(src)["cases"][1]
    with pytest.raises(ValueError, match="base"):
        finalize.review(src, rows[1] | {"image": rows[2]["image"]}, record)
    (src.frozen / rows[1]["instance_id"] / "candidate.patch").write_bytes(b"different")
    with pytest.raises(ValueError):
        finalize.finalize(src, dst, 1)
    assert not dst.frozen.exists()
    assert not (dst.directory / dst.name).exists()


def test_offline_launch_changes_only_container_setup():
    script = harness(HARNESS)
    ast.parse(script.split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0])
    assert script.split("app(args=", 1)[1] == HARNESS.split("app(args=", 1)[1]
    assert 'PIP_NO_BUILD_ISOLATION="0"' in script and 'PIP_NO_INDEX="1"' in script and 'network_mode="none"' in script
    with pytest.raises(ValueError):
        harness("other")
