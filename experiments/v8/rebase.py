"""Replay exact V8 edits written against a frozen V7 checkout, without a model call."""

import json
import re
import subprocess
from pathlib import Path

import typer

from experiments.v7.dev import digest, load
from experiments.v7.pilot import CASES, sandbox
from experiments.v7.revision import build_patch
from experiments.v8.flow import OUT, ROOT, V7, candidate, folder, history, parallel, previous, probes, verify_image
from experiments.visible_pair import save


def exact_edits(files: dict[str, str], edits: list[dict]) -> tuple[bytes, dict[str, str]]:
    """Reject overlapping occurrences, including self-overlapping strings missed by str.count."""
    delta = build_patch(files, edits)
    if not delta:
        raise ValueError("No change")
    expected = files.copy()
    for edit in sorted(edits, key=lambda e: files[e["path"]].index(e["old"]), reverse=True):
        path, old = edit["path"], edit["old"]
        pos = files[path].index(old)
        if files[path].find(old, pos + 1) >= 0:
            raise ValueError("Ambiguous anchor")
        expected[path] = expected[path][:pos] + edit["new"] + expected[path][pos + len(old) :]
    return delta, expected


def rebase(case: str, info: dict, prior: bytes, edits: list[dict]) -> bytes:
    paths = sorted({e["path"] for e in edits})
    if not paths or any(
        path not in info["sources"]
        or not re.fullmatch(r"[\w./-]+\.py", path)
        or not path.startswith(CASES[case][1])
        or set(path.split("/")) & {"", ".", "..", "tests", "test"}
        or re.search(r"/(test_|conftest\.)|_test\.py$", path)
        for path in paths
    ):
        raise ValueError("Unreviewed source path")

    with sandbox(case, info["image"], prior) as env:

        def run(*args: str, data: bytes | None = None) -> bytes:
            return subprocess.run(
                ["docker", "exec", "-i", "-w", "/testbed", env.container_id, *args],
                input=data if data is not None else b"",
                timeout=20,
                capture_output=True,
                check=True,
            ).stdout

        files = {path: run("cat", "--", path).decode() for path in paths}
        delta, expected = exact_edits(files, edits)
        run("git", "apply", "-", data=delta)
        # build_patch can trim duplicated model context. Do not permit that in this exact replay.
        if any(run("cat", "--", path) != text.encode() for path, text in expected.items()):
            raise ValueError("Applied bytes differ from the literal replacements")
        patch = run("git", "diff", "--no-ext-diff", "--no-renames", "HEAD", "--")
        if not patch:
            raise ValueError("Reverted to clean base")
        return patch


def main(name: str, only: str, source: str = "iter-01", evidence: str = "evidence-a"):
    rows, records = history()
    checks, reviews = probes()
    cases = only.split(",")
    if len(set(cases)) != len(cases) or not set(cases) <= checks.keys() & rows.keys():
        raise ValueError("Use unique reviewed development IDs")
    src, inputs = folder(source), folder(evidence)
    pending = []
    for case in cases:
        status = src / case / "result.json"
        if not status.exists() or load(status)["status"] != "accepted":
            pending.append(case)
    if not pending:
        return

    def replay(case: str, out: Path) -> dict:
        original, observed = previous(case, records[case])
        info = load(inputs / case / "result.json")
        feedback = load(src / case / "feedback.json")
        script = checks[case]
        if not (
            info["status"] == "reproduced"
            and info["image"] == verify_image(case)
            and info["predecessor"] == digest(original)
            and info["check"] == digest(script.encode())
            and info["review"] == digest(reviews[case].encode())
            and info["prior"] == observed | {"public:contract": "failed"}
            and info["base"] == load(V7 / "dev-01" / case / "base/observed.json") | {"public:contract": "failed"}
            and feedback["issue"] == rows[case]["problem_statement"]
            and feedback["previous_patch"].encode() == original
            and feedback["additional_check"] == script
            and feedback["original_source"].keys() == info["sources"].keys()
        ):
            raise ValueError("Changed development evidence")
        response = src / case / "response.json"
        payload = response.read_bytes()
        edits = json.loads(payload)["edits"]
        provenance = {
            "response": response.relative_to(OUT).as_posix(),
            "response_sha256": digest(payload),
            "evidence": inputs.relative_to(ROOT).as_posix(),
            "edits": len(edits),
            "application": "literal_on_v7",
        }
        save(out, "provenance.json", provenance)
        patch = rebase(case, info, original, edits)
        return candidate(case, info, patch, script, out) | provenance

    parallel(pending, folder(name), replay, workers=2)


if __name__ == "__main__":
    typer.run(main)
