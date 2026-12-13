"""Correct the remaining dev logging failure. Retain the other 22 submitted patches byte for byte."""

import json
import logging
import shutil
from pathlib import Path

import typer

from experiments.v7.dev import digest, load
from experiments.v7.pilot import ROOT, visible
from experiments.v8.flow import OUT, boundary, history, verify_image
from experiments.v8.focus import TASK, RangeModel, difference, edit_lines, render
from experiments.v8.freeze import predictions
from experiments.v81.checks import CHECKS
from experiments.visible_pair import save

CASE = "pydicom__pydicom-901"
V8 = OUT / "freeze-member-a-v8"
HASH = "b0dc47d11a50e94727668be9a283723fed4b82a5fce4b68efd67ca6c562030a0"
CURRENT = ROOT / "runs/v81"
FILE = "pydicom/config.py"
MODEL = "member-a-v81"
RATIONALE = """The previous library implementation swapped the silent fallback and the stream as mutually
exclusive handlers. It had a passing import check but two dev checks for explicit output failed. The silent
library handler must remain attached. A debug stream is additive and optional. Changing logger level is
a third separate concern. Retain any client-configured handler instance, formatter and propagation."""
REQUEST = """At import add precisely one permanent logging.NullHandler and set debugging=False without
setting the logger's level or configuring output on any client handler. Define a single module-owned
StreamHandler instance with the simple original formatter, initially detached. The debug function should
accept debug_on=True and default_handler=True as separate optional positional or keyword arguments.
debug_on only controls logger level DEBUG vs WARNING and the boolean debugging. default_handler only
controls addHandler or removeHandler of the same optional library stream. Both operations are idempotent.
Keep the NullHandler permanently, even when stream output is enabled. Never remove or reorder the caller's
own handlers. Remove the import-time debug call. Replace lines 63-68 and 113-132 only. No unrelated edits."""


def inputs():
    rows, _ = history()
    audit = load(OUT / "member-a-v8-audit.json")
    if (
        digest((V8 / "predictions.jsonl").read_bytes()) != HASH
        or audit["predictions_sha256"] != HASH
        or audit["verified_patches"] != 23
        or audit["counts"]["resolved"] != 22
        or [x["instance_id"] for x in audit["results"] if x["resolved"] is not True] != [CASE]
    ):
        raise ValueError("Unexpected predecessor")
    manifest = {r["instance_id"]: r for r in load(V8 / "manifest.json")["cases"]}
    for name, script in CHECKS.items():
        prior = load(CURRENT / "negative" / (name + ".json"))
        if (
            prior["status"] != "failed"
            or prior["script_sha256"] != digest(script.encode())
            or prior["patch_sha256"] != manifest[CASE]["sha256"]
        ):
            raise ValueError("Missing demonstration of the regression")
    before = OUT / "evidence-b" / CASE
    source = load(before / "source.json")[FILE]
    if digest(source.encode()) != load(before / "result.json")["sources"][FILE]:
        raise ValueError("Clean source mismatch")
    excerpt, allowed = render(source, [[63, 68], [113, 132]])
    data = {
        "issue": rows[CASE]["problem_statement"],
        "cause": RATIONALE,
        "requirements": REQUEST,
        "clean_source": excerpt,
        "file": FILE,
    }
    return rows, manifest, source, allowed, data


def verify(patch, image, out):
    observed = visible(CASE, image, out, "verification", patch)
    for name, script in CHECKS.items():
        observed["public:" + name] = boundary(CASE, image, patch, script, out, name)
    if set(observed.values()) != {"passed"} or len(observed) < 7:
        raise ValueError("New patch must pass all three independent checks and the repository tests")
    return observed


def main(execute: bool = False, freeze: bool = False, attempt: int = typer.Option(1, min=1, max=99)):
    logging.disable(logging.CRITICAL)
    rows, manifest, source, allowed, data = inputs()
    image = verify_image(CASE)
    out = CURRENT / f"fix-{attempt:02d}" / CASE
    prompt = TASK + json.dumps(data, ensure_ascii=False)
    checked = CURRENT / "plan.json"
    if not execute and not freeze:
        with checked.open("x", encoding="utf8") as path:
            json.dump(
                {
                    "sha256": digest(prompt.encode()),
                    "image": image,
                    "diagnosis": RATIONALE,
                    "requirements": REQUEST,
                    "version": "v81",
                },
                path,
                indent=2,
            )
        print("Confirmed the only remaining failure in both probes, all 22 other patches retained.")
        return
    if load(checked)["sha256"] != digest(prompt.encode()) or load(checked)["image"] != image:
        raise ValueError("Changed after review")
    if execute:
        out.mkdir(parents=True, exist_ok=False)
        save(out, "feedback.json", data)
        response = RangeModel(ROOT, out, f"v81-fix-{attempt:02d}").revision(prompt)
        save(out, "response.json", response)
        changed = edit_lines(source, allowed, response["edits"])
        patch = difference(FILE, source, changed)
        if digest(patch) == manifest[CASE]["sha256"]:
            raise ValueError("Unchanged implementation")
        observed = verify(patch, image, out)
        (out / "selected.patch").write_bytes(patch)
        save(out, "result.json", {"observed": observed, "sha256": digest(patch)})
        print("New independent checks passed", digest(patch), flush=True)
    if not freeze:
        return
    selected = load(out / "result.json")
    candidate = (out / "selected.patch").read_bytes()
    if digest(candidate) != selected["sha256"]:
        raise ValueError("Unverified candidate")
    target = CURRENT / ("freeze-" + MODEL)
    target.mkdir()
    patches = {}
    records = []
    for case in rows:
        dest = target / case
        dest.mkdir()
        record = manifest[case].copy()
        original = (V8 / case / "verification/candidate.patch").read_bytes()
        if digest(original) != record["sha256"]:
            raise ValueError("Original frozen patch changed")
        if case == CASE:
            if verify(candidate, image, dest) != selected["observed"]:
                raise ValueError("Independent rerun changed")
            patches[case] = candidate
            record.update(
                {
                    "from": f"v81/fix-{attempt:02d}",
                    "revision": True,
                    "sha256": digest(candidate),
                    "boundary": "passed",
                    "additional_checks": list(CHECKS),
                }
            )
        else:
            patches[case] = original
            record.update({"from": "v8", "revision": False})
            (dest / "verification").mkdir()
            (dest / "verification/candidate.patch").write_bytes(original)
        record["draft_sha256"] = digest(original)
        records.append(record)
        save(dest, "verified.json", record)
    snap = target / "source-at-freeze"
    snap.mkdir()
    for p in Path(__file__).parent.glob("*.py"):
        shutil.copyfile(p, snap / p.name)
    predictions(target, MODEL, records, patches, base_sha256=HASH)


if __name__ == "__main__":
    typer.run(main)
