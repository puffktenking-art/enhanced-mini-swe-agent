"""Assemble pinned B+C or A+B+C test trees without touching any development branch."""

import argparse
import io
import json
import re
import subprocess
import tarfile
from pathlib import Path, PureWindowsPath

ROOT = Path(__file__).resolve().parents[2]
C_REV = "043f2e05e4c250c590a60ce83d8816133516b1f4"
A_REV = "0c950cb2c1be3e2e9e42ef3abad1bcd2d6b96c11"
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


def stage(dest: Path, *, b: str = "HEAD", c: str | None = C_REV, a: str | None = None) -> dict:
    refs = {"b": b}
    if c:
        refs["c"] = c
    if a:
        if not c:
            raise ValueError("The ABC comparison requires C")
        refs["a"] = a
    if any(ref != "HEAD" and not re.fullmatch("[a-f0-9]{40}", ref) for ref in refs.values()):
        raise ValueError("Expected a full commit hash or local HEAD")
    commits = {key: git("rev-parse", "--verify", f"{ref}^{{commit}}").decode().strip() for key, ref in refs.items()}
    dest = dest.resolve()
    if dest.is_relative_to(ROOT):
        raise ValueError("Choose a fresh external test directory")
    dest.mkdir(parents=True, exist_ok=False)
    for key, rev in commits.items():
        raw = git("archive", "--format=tar", rev, *PATHS[key])
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
            for entry in archive:
                if entry.isdir() or (key != "b" and entry.name == SHARED):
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
    parser.add_argument("--c", default=C_REV)
    parser.add_argument("--b-only", action="store_true", help="Freeze the B standalone and mini baseline")
    parser.add_argument("--a", nargs="?", const=A_REV, help="Include A, optionally specifying a newer commit")
    args = parser.parse_args()
    print(stage(args.destination, b=args.b, c=None if args.b_only else args.c, a=args.a))
