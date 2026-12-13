"""Isolated local environments for the 23 public SWE-bench Lite development tasks."""

import hashlib
import json
import re
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from minisweagent.environments.docker import DockerEnvironment

_PUBLIC = "ab8556ee6cf43dd248b40cfb63f70935f45a26a481ca578e76f685641e262859"
_PROVENANCE = "b7f49559f486ea18805f0dd4fbbb1e57c17ecaeab4be318d76d2fe5fac306a54"


def _verified(path: Path, digest: str) -> dict | list:
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Unexpected development metadata: {path.name}")
    return json.loads(data)


def cases(root: Path) -> list[dict]:
    rows = _verified(root / "dev-public.json", _PUBLIC)
    provenance = _verified(root / "scoring/v7-official-dev.provenance.json", _PROVENANCE)
    images = provenance["image_ids"]
    if (
        provenance["split"] != "dev"
        or len(rows) != 23
        or len(images) != 23
        or {row["instance_id"] for row in rows} != set(images)
        or any(not re.fullmatch(r"sha256:[0-9a-f]{64}", image) for image in images.values())
        or any(not re.fullmatch(r"[0-9a-f]{40}", row["base_commit"]) for row in rows)
    ):
        raise ValueError("Expected exactly 23 pinned development tasks")
    return [
        {k: row[k] for k in ("instance_id", "problem_statement", "base_commit")} | {"image": images[row["instance_id"]]}
        for row in rows
    ]


_PREPARE = r"""
set -euo pipefail
test "$(pwd -P)" = /testbed && test -d .git && test ! -L .git || exit 1
git checkout --quiet --detach "$base"
test "$(git rev-parse HEAD)" = "$base"
test -z "$(git status --porcelain)"
commits() {
    git cat-file --batch-all-objects --batch-check='%(objecttype)' | awk '$1=="commit" {n++} END {print n+0}'
}
# A shallow boundary alone would leave other commits in the original object store.
if test "$(commits)" != 1; then
    snapshot=$(mktemp -d)
    git init --quiet "$snapshot"
    git -C "$snapshot" -c protocol.file.allow=always fetch --quiet --no-tags --depth=1 file:///testbed "$base"
    git -C "$snapshot" update-ref --no-deref HEAD "$base"
    test "$(git -C "$snapshot" rev-parse HEAD)" = "$base"
    rm -rf -- /testbed/.git
    mv "$snapshot/.git" /testbed/.git
    rmdir "$snapshot"
    git reset --quiet --mixed HEAD
    test "$(commits)" = 1
fi
test "$(git rev-parse HEAD)" = "$base"
test "$(git rev-list --all --count)" = 1
test -z "$(git status --porcelain)"
"""


@contextmanager
def sandbox(row: dict) -> Iterator[DockerEnvironment]:
    image, base = row["image"], row["base_commit"]
    if not any(
        (item["instance_id"], item["image"], item["base_commit"]) == (row["instance_id"], image, base)
        for item in cases(Path(__file__).resolve().parents[3])
    ):
        raise ValueError("Unknown development task, base or image")
    env = DockerEnvironment(
        image=image,
        executable="docker",
        cwd="/testbed",
        interpreter=["bash", "-c"],
        env={
            "PATH": "/opt/miniconda3/envs/testbed/bin:/usr/local/bin:/usr/bin:/bin",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PAGER": "cat",
        },
        run_args=[
            "--pull=never",
            "--rm",
            "--network=none",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--memory=3g",
            "--cpus=2",
            "--pids-limit=256",
        ],
    )
    container = env.container_id
    try:
        state = subprocess.check_output(
            [
                "docker",
                "container",
                "inspect",
                "--format",
                "{{.Image}} {{.HostConfig.NetworkMode}} {{len .Mounts}}",
                container,
            ],
            text=True,
            timeout=20,
        )
        if state.strip() != f"{image} none 0":
            raise RuntimeError("Expected the pinned image with no network or mounts")
        result = env.execute({"command": f"base={base}\n" + _PREPARE}, timeout=120)
        if result["returncode"] != 0:
            raise RuntimeError(f"Could not isolate {row['instance_id']} at its development base")
        yield env
    finally:
        env.container_id = None
        subprocess.run(["docker", "container", "rm", "-f", container], check=True, capture_output=True, timeout=30)
