"""Evidence-gated development revisions. Never read the scoring dataset or evaluator tests here."""

import logging
import re
import shlex
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import typer

from experiments.v7.dev import dataset, digest, image_for, load
from experiments.v7.gate import accept, failures, optional_probe
from experiments.v7.pilot import CASES, EXAMPLES, ROOT, sandbox, visible
from experiments.v7.revision import prompt_source
from experiments.visible_pair import save

OUT = ROOT / "runs/v8"
V7 = ROOT / "runs/v7"
PREVIOUS = V7 / "freeze-member-a-v7"
OLD_HASH = "265c25b9ed7edf644a7acff71c7d040a9fafa07415e10b6e9bfdec7c8cd30f4f"


def folder(name: str) -> Path:
    if not re.fullmatch("[a-z][a-z0-9-]{1,49}", name):
        raise ValueError("Expected a new run name")
    return OUT / name


def history() -> tuple[dict, dict]:
    rows = dataset()
    archive = load(PREVIOUS / "manifest.json")
    audit = load(V7 / "audit-01.json")
    actual = digest((PREVIOUS / "predictions.jsonl").read_bytes())
    if not (
        actual == OLD_HASH == archive["sha256"] == audit["predictions_sha256"]
        and archive["split"] == "dev"
        and audit["counts"]["resolved"] == 14
    ):
        raise ValueError("Unexpected predecessor")
    records = {r["instance_id"]: r for r in audit["results"]}
    if rows.keys() != records.keys() or len(archive["cases"]) != 23:
        raise ValueError("Unexpected development IDs")
    return rows, records


def previous(case: str, record: dict) -> tuple[bytes, dict]:
    src = PREVIOUS / case / "verification"
    patch = (src / "candidate.patch").read_bytes()
    checks = load(src / "observed.json")
    if digest(patch) != record["patch_sha256"] or checks["public:example"] != "passed":
        raise ValueError("Unverified V7 bytes or checks")
    return patch, checks


def probes():
    from experiments.v8 import astroid, dicom, sql

    checks = astroid.CHECKS | dicom.CHECKS | sql.CHECKS
    reviews = astroid.REVIEWS | dicom.REVIEWS | sql.REVIEWS
    if checks.keys() != reviews.keys():
        raise ValueError("Incomplete review")
    return checks, reviews


def verify_image(case: str) -> str:
    image = image_for(case)
    manifest = load(V7 / "dev-01" / case / "manifest.json")
    if (
        image != manifest["image"]
        or digest(EXAMPLES[case].encode()) != manifest["public_sha256"]
        or CASES[case][2] != manifest["tests"]
        or CASES[case][0] != manifest["base_commit"]
    ):
        raise ValueError("Dev inputs changed")
    return image


def boundary(case: str, image: str, patch: bytes, script: str, out: Path, name: str) -> str:
    """An outage is not a negative observation. Only explicit failing assertions count."""

    def check():
        with sandbox(case, image, patch) as env:
            result = env.execute({"command": shlex.join(["python", "-c", script])}, timeout=35)
        (out / (name + ".log")).write_text(result["output"], encoding="utf8")
        if result["returncode"] == 0:
            return "passed"
        if result["returncode"] == 1 and re.search(r"(?m)^AssertionError(:|$)", result["output"]):
            return "failed"
        raise RuntimeError("Check failed to execute")

    observation = optional_probe(check)
    save(out, name + ".json", observation)
    return observation["status"]


def source_files(case: str, image: str, patch: str, review: str):
    paths = re.findall(r"^\+\+\+ b/([\w./-]+\.py)$", patch, re.M)
    anchors = re.findall(r"@([\w./-]+\.py):(\d+)", review)
    paths = sorted(set(paths) | {p for p, _ in anchors})
    if not paths or any(
        not p.startswith(CASES[case][1])
        or ".." in p.split("/")
        or re.search(r"/(tests?/|test_|conftest\.)|_test\.py$", p)
        for p in paths
    ):
        raise ValueError("Expected a product source location")
    with sandbox(case, image) as env:
        files = {
            p: subprocess.check_output(
                ["docker", "exec", "-w", "/testbed", env.container_id, "cat", p], timeout=15, stderr=subprocess.PIPE
            ).decode()
            for p in paths
        }
    snippets = {
        p: prompt_source(content, patch, p, tuple(int(n) for name, n in anchors if name == p))
        for p, content in files.items()
    }
    return files, snippets


def parallel(cases, target, work, workers):
    target.mkdir(exist_ok=False, parents=True)
    logging.disable(logging.CRITICAL)
    for case in cases:
        (target / case).mkdir()

    def invoke(case):
        out = target / case
        try:
            answer = work(case, out)
            save(out, "result.json", answer)
            print(case, answer["status"], flush=True)
            return True
        except Exception as exc:
            save(out, "error.json", {"exception": type(exc).__name__})
            print(case, type(exc).__name__, flush=True)
            return False

    with ThreadPoolExecutor(max_workers=workers) as pool:
        if not all(list(pool.map(invoke, cases))):
            raise typer.Exit(1)


def qualify(base, prior, after):
    if not accept(base, prior, after):
        return False
    return "public:contract" in failures(base, prior) and after.get("public:contract") == "passed"


def check(name: str, only: str = "", offline: str = "offline-a", workers: int = typer.Option(3, min=1, max=4)):
    """Confirm the new checks detect the old failure without making API calls."""
    rows, records = history()
    checks, reviews = probes()
    pending = {case for case, r in records.items() if r["resolved"] is False}
    if checks.keys() != pending:
        raise ValueError("Restrict this pass to unresolved development cases")
    cases = list(checks) if not only else only.split(",")
    if not set(cases) <= pending:
        raise ValueError("Unknown dev case")

    def run(case, out):
        image = verify_image(case)
        original, old_obs = previous(case, records[case])
        base = load(V7 / "dev-01" / case / "base/observed.json")
        if set(base) != set(old_obs) or set(old_obs.values()) != {"passed"}:
            raise ValueError("Prior visible failures require separate analysis")
        script = checks[case]
        compile(script, case, "exec")
        if offline and offline != "fresh":
            saved = folder(offline) / case
            report = load(saved / "record.json")
            if report["case"] != case or report["script"] != digest(script.encode()) or report["image"] != image:
                raise ValueError("Different offline evidence")
            for name, results in (("base", base), ("v7", old_obs)):
                result = report["results"][name]
                log = (saved / (name + ".log")).read_text(encoding="utf8")
                if (
                    result["exit"] != 1
                    or not re.search(r"(?m)^AssertionError(:|$)", log)
                    or not log.endswith(result["trace"])
                ):
                    raise ValueError("Need an explicit offline failure")
                (out / (name + ".log")).write_text(log, encoding="utf8")
                results["public:contract"] = "failed"
        else:
            base["public:contract"] = boundary(case, image, b"", script, out, "base")
            old_obs["public:contract"] = boundary(case, image, original, script, out, "v7")
        files, snippets = source_files(case, image, original.decode(), reviews[case])
        save(out, "source.json", files)
        save(
            out,
            "evidence.json",
            {
                "issue": rows[case]["problem_statement"],
                "previous_patch": original.decode(),
                "review": reviews[case],
                "example": EXAMPLES[case],
                "additional_check": script,
                "original_source": snippets,
            },
        )
        return {
            "status": "reproduced" if "public:contract" in failures(base, old_obs) else "inconclusive",
            "base": base,
            "prior": old_obs,
            "image": image,
            "predecessor": digest(original),
            "check": digest(script.encode()),
            "review": digest(reviews[case].encode()),
            "sources": {p: digest(v.encode()) for p, v in files.items()},
        }

    parallel(cases, folder(name), run, workers)


def candidate(case, info, patch, script, out):
    obs = visible(case, info["image"], out, "revision", patch)
    obs["public:contract"] = boundary(case, info["image"], patch, script, out, "contract")
    good = qualify(info["base"], info["prior"], obs)
    if good:
        (out / "selected.patch").write_bytes(patch)
    return {
        "status": "accepted" if good else "rejected",
        "observed": obs,
        "sha256": digest(patch),
        "prior_sha256": info["predecessor"],
        "check": info["check"],
        "image": info["image"],
    }


if __name__ == "__main__":
    typer.run(check)
