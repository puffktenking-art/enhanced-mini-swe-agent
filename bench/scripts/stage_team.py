"""Assemble pinned B+C or A+B+C test trees without touching any development branch.

Historical profiles require a full Git checkout of main. A ZIP or shallow clone
does not contain the pinned revisions used to reconstruct the original comparisons.
"""

import argparse
import io
import json
import re
import subprocess
import tarfile
from pathlib import Path, PureWindowsPath

ROOT = Path(__file__).resolve().parents[2]
C_REV = "3acd06629145c99637f2e487546a463e322bd379"
A_REV = "0c950cb2c1be3e2e9e42ef3abad1bcd2d6b96c11"
LEGACY_C = "043f2e05e4c250c590a60ce83d8816133516b1f4"
BASELINE_B = "de98f1ead79609a90f1de9c016436e458b0a1bd3"
JOINT_B = "d1ae7e260bc3a7a8befe257d3192120d6c92ad49"
MARKER = "bench/scripts/team_sources.json"
BUNDLES = {
    LEGACY_C: "c49ed4307e5266f1ee92fceb3878eac900419ca3",
    C_REV: "a40aa3fc2286b840e3abe151efe757e83b2be4bb",
    A_REV: "a40aa3fc2286b840e3abe151efe757e83b2be4bb",
}
PROFILES = {
    **{arm: (BASELINE_B, None, None) for arm in ("mini", "SWE-agent", "B-Trace")},
    "BC-Guard": ("1c50fdf61e4e17a9f59d12e0a33943d6cebd3b69", LEGACY_C, None),
    "BC-Current": ("790a57a6aff031d2da033c10941b2c34e2b9a993", C_REV, None),
    "BC-Preview": ("deb6780eb95987a49598ebba74692af7b8bdaf3a", C_REV, None),
    "BC-Context-Preview": ("692589485fbe406905290d5cbdb2f936ea5a295f", C_REV, None),
    "ABC-Guide": (JOINT_B, LEGACY_C, A_REV),
    "ABC-Guide-Preview": (JOINT_B, C_REV, A_REV),
}
SHARED = "src/minisweagent/enhanced/__init__.py"
PATHS = {
    "b": ["src", "tests", "experiments", "bench/scripts", "pyproject.toml"],
    "c": [
        "src/minisweagent/enhanced",
        "src/minisweagent/config/enhanced",
        "tests/enhanced",
        "experiments/patch_diagnosis/mini_c_only.py",
    ],
    "a": [
        "src/minisweagent/enhanced/issue",
        "src/minisweagent/enhanced/testing/__init__.py",
        "src/minisweagent/enhanced/testing/core.py",
        "src/minisweagent/enhanced/testing/feedback.py",
        "experiments/v7/gate.py",
        "tests/enhanced/test_issue.py",
        "tests/enhanced/test_issue_real_inputs.py",
        "tests/enhanced/test_testing.py",
        "tests/enhanced/test_v7_gate.py",
    ],
}


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(ROOT), *args])


def resolve(rev: str) -> str:
    if rev != "HEAD" and not re.fullmatch("[a-f0-9]{40}", rev):
        raise ValueError("Expected a full commit hash or local HEAD")
    return git("rev-parse", "--verify", f"{rev}^{{commit}}").decode().strip()


def source(key: str, rev: str) -> tuple[str, list[str]]:
    """Use only the imported files from the integration history, even in a single-branch clone."""
    if key != "b" and rev in BUNDLES:
        commit = BUNDLES[rev]
        bundle = json.loads(git("show", f"{commit}:{MARKER}"))
        if bundle.get(key) != rev:
            raise ValueError("Unexpected module in the pinned bundle")
        return commit, bundle["files"][key]
    return resolve(rev), PATHS[key]


def stage(
    dest: Path, *, b: str = "HEAD", c: str | None = "auto", a: str | None = None, profile: str | None = None
) -> dict:
    if profile:
        if (b, c, a) != ("HEAD", "auto", None):
            raise ValueError("Choose a profile or explicit revisions, not both")
        b, c, a = PROFILES[profile]
    b = resolve(b)
    bundle = json.loads(git("show", f"{b}:{MARKER}")) if git("ls-tree", b, MARKER) else {}
    c = bundle.get("c", C_REV) if c == "auto" else c
    a = bundle.get("a", A_REV) if a == "auto" else a
    refs = {"b": b}
    if c:
        refs["c"] = c
    if a:
        if not c:
            raise ValueError("The ABC comparison requires C")
        refs["a"] = a
    embedded = {k for k in ("a", "c") if k in refs and bundle.get(k) == refs[k]}
    omit = {name for k, names in bundle.get("files", {}).items() if k not in embedded for name in names}
    archives = {k: source(k, rev) for k, rev in refs.items() if k not in embedded}
    commits = {k: archives[k][0] if rev == "HEAD" else rev for k, rev in refs.items()}
    if embedded:
        commits["integrated"] = b
    dest = dest.resolve()
    if dest.is_relative_to(ROOT):
        raise ValueError("Choose a fresh external test directory")
    dest.mkdir(parents=True, exist_ok=False)
    for key, (rev, paths) in archives.items():
        raw = git("archive", "--format=tar", rev, "--", *paths)
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
            for entry in archive:
                if entry.isdir() or (key != "b" and entry.name == SHARED) or (key == "b" and entry.name in omit):
                    continue
                target = (dest / entry.name).resolve()
                if (
                    not entry.isfile()
                    or not target.is_relative_to(dest)
                    or "\\" in entry.name
                    or ":" in entry.name
                    or PureWindowsPath(entry.name).is_reserved()
                ):
                    raise ValueError(f"Unsafe or unsupported entry {entry.name}")
                payload = archive.extractfile(entry).read()
                if target.exists() and target.read_bytes() != payload:
                    raise ValueError(f"Conflicting file {entry.name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(payload)
    (dest / "team.json").write_text(json.dumps(commits, indent=2) + "\n", encoding="utf-8")
    return commits


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--b", default="HEAD")
    parser.add_argument("--c", default="auto")
    parser.add_argument("--profile", choices=sorted(PROFILES), help="Reproduce a pinned comparison from this branch")
    parser.add_argument("--b-only", action="store_true", help="Freeze the B standalone and mini baseline")
    parser.add_argument("--a", nargs="?", const="auto", help="Include A, optionally specifying a different commit")
    args = parser.parse_args()
    print(stage(args.destination, b=args.b, c=None if args.b_only else args.c, a=args.a, profile=args.profile))
