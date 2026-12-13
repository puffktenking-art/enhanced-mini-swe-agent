"""Keep every conclusive grade and accept only same-input repeats of infrastructure failures."""

import shutil
from pathlib import Path

import typer
from b42_sources import read, sha, write

IDENTITY = ("instance_id", "base", "image", "patch_sha256", "script_sha256")
FINAL = {"resolved", "unresolved", "empty", "invalid"}


def build_retry(folder: Path, identity: dict, script: str) -> dict:
    """Allow extra wall time only when the same evaluation never reached its test section."""
    prior = read(folder / "grade.json")
    marker = "Start Test Output"
    if (
        prior["status"] != "infra"
        or prior["resolved"]
        or marker not in script
        or any(prior[k] != identity[k] for k in IDENTITY)
        or prior.get("httpbin") != identity.get("httpbin")
    ):
        raise ValueError("Expected identical inputs and a pre-test infrastructure failure")
    log = folder / "evaluation.log"
    if not log.stat().st_size or marker.encode() in log.read_bytes():
        raise ValueError("Missing build evidence or tests already started")
    return {"previous_sha256": sha(folder / "grade.json"), "timeout_seconds": 900}


def index(root: Path) -> dict[Path, dict]:
    return {p.parent.relative_to(root): read(p) for p in root.glob("*/*/grade.json")}


def reconcile(primary: Path, retries: Path, output: Path) -> None:
    """Write a fresh comparison directory alongside both input directories. Keep the raw evidence in place."""
    primary, retries, output = primary.resolve(), retries.resolve(), output.resolve()
    if output.exists() or len({primary.parent, retries.parent, output.parent}) != 1:
        raise ValueError("Expected a fresh output beside the two grade directories")
    first, second = index(primary), index(retries)
    failures = {p for p, g in first.items() if g["status"] == "infra"}
    if not failures or second.keys() != failures:
        raise ValueError("Repeat exactly the infrastructure failures")
    selected = {}
    for name, prior in first.items():
        result = second.get(name, prior)
        if (
            prior["instance_id"] != name.parts[0]
            or any(result[k] != prior[k] for k in IDENTITY)
            or result.get("httpbin") != prior.get("httpbin")
        ):
            raise ValueError(f"Changed grade inputs for {name}")
        if (
            prior["resolved"] is not (prior["status"] == "resolved")
            or result["resolved"] is not (result["status"] == "resolved")
            or result["status"] not in FINAL
            or (name in failures and result["status"] in {"empty", "invalid"})
        ):
            raise ValueError(f"Incomplete grade for {name}")
        folder = (retries if name in failures else primary) / name
        if "build_retry" in result and result["build_retry"]["previous_sha256"] != sha(primary / name / "grade.json"):
            raise ValueError(f"Retry provenance changed for {name}")
        if result["status"] in {"resolved", "unresolved"}:
            report = read(folder / "official.json")
            if (
                not (folder / "evaluation.log").is_file()
                or not report["patch_successfully_applied"]
                or report.get("infra_failure")
                or report["resolved"] is not result["resolved"]
            ):
                raise ValueError(f"Inconsistent official report for {name}")
        selected[name] = folder
    output.mkdir()
    audit = {}
    for name, folder in selected.items():
        dest = output / name
        dest.mkdir(parents=True)
        for file in ("grade.json", "official.json"):
            if (folder / file).is_file():
                shutil.copyfile(folder / file, dest / file)
        if (folder / "evaluation.log").is_file():
            (dest / "evaluation.log").hardlink_to(folder / "evaluation.log")
        audit[name.as_posix()] = {
            "source": folder.relative_to(output.parent).as_posix(),
            "first_grade": sha(primary / name / "grade.json"),
            "selected_grade": sha(dest / "grade.json"),
        }
    write(output / "sources.json", audit)
    print(f"{len(first) - len(failures)} retained, {len(failures)} infrastructure repeats verified")


if __name__ == "__main__":
    typer.run(reconcile)
