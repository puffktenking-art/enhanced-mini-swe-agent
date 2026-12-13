"""Score the frozen source-only development batch with preinstalled build tools."""

import json

import typer

from experiments.v10 import score as official
from experiments.v10.score import ROOT, Run, digest, verify

_CREATE = '    return create(self, images[image], command=command, network_mode="none", **kwargs)'
_POLICY = """    if any(kwargs.get(k) for k in ("privileged","volumes","mounts","devices","volumes_from")):
        raise RuntimeError("Only unmounted local containers are allowed")
    kwargs["cap_add"] = []
    kwargs["security_opt"] = ["no-new-privileges"]
    env = kwargs.get("environment") or {}
    if isinstance(env, list):
        env = dict(item.split("=", 1) for item in env)
    # pip's negative option is a store_false flag. In these images 0 disables build isolation.
    kwargs["environment"] = dict(env, PIP_NO_BUILD_ISOLATION="0", PIP_NO_INDEX="1",
                                 PIP_DISABLE_PIP_VERSION_CHECK="1")
"""


def harness(base: str) -> str:
    if base.count(_CREATE) != 1:
        raise ValueError("Unexpected local container launcher")
    return base.replace(_CREATE, _POLICY + _CREATE)


def verify_projection(target: Run) -> None:
    audit = json.loads((target.directory / target.name / "source-audit.json").read_bytes())
    source = Run(target.root, audit["source"], target.public_digest)
    before, after = verify(source), verify(target)
    if (
        audit["target"] != target.name
        or audit["source_predictions_sha256"] != before["sha256"]
        or audit["predictions_sha256"] != after["sha256"]
    ):
        raise ValueError("Expected a verified frozen source-only projection")
    for raw, clean, decision in zip(before["cases"], after["cases"], audit["cases"], strict=True):
        if (
            raw["instance_id"] != decision["instance_id"]
            or clean["instance_id"] != decision["instance_id"]
            or raw["sha256"] != decision["raw_sha256"]
            or clean["sha256"] != decision["sha256"]
        ):
            raise ValueError("Mismatched review")


def main(name: str) -> None:
    """Run the official scorer once. Keep the exact launch script for audit."""
    target = Run(ROOT, name)
    verify_projection(target)
    if target.official.exists():
        raise FileExistsError("Scoring already started")
    base = official.HARNESS
    local = harness(base)
    record = target.directory / f"offline-scorer-{name}.sh"
    with record.open("xb") as stream:
        stream.write(local.encode())
    print("Offline launcher", digest(record.read_bytes()), flush=True)
    try:
        official.HARNESS = local
        official.score(name)
    finally:
        official.HARNESS = base


if __name__ == "__main__":
    typer.run(main)
