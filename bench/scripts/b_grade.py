"""Grade already frozen predictions in fresh offline containers with the upstream SWE-bench evaluator."""

import argparse
import hashlib
import logging
import re
from pathlib import Path

import pyarrow.parquet as pq
from b42_sources import read, write
from b_grade_retry import build_retry
from b_runtime import image_for, pipe, workspace
from swebench.harness.grading import get_eval_report
from swebench.types import TestSpec


def evaluation_script(row: dict) -> str:
    script = row["eval_script"].replace("\r\n", "\n")
    if row["log_parser"] == "parse_log_sphinx":
        # A verbose tox run may still return only dots from pytest. The upstream parser needs case IDs.
        script = re.sub(r"^(tox --current-env -epy\d+ -v -- )(?=\S)", r"\1-vv -rA --color=no ", script, flags=re.M)
    return script


def spec_for(row: dict) -> TestSpec:
    return TestSpec(
        instance_id=row["instance_id"],
        image=row["image"],
        repo=row["repo"],
        version=row["version"],
        log_parser=row["log_parser"],
        eval_type=row["eval_type"],
        eval_script_list=evaluation_script(row).splitlines(),
        FAIL_TO_PASS=row["FAIL_TO_PASS"],
        PASS_TO_PASS=row["PASS_TO_PASS"],
    )


def grade(
    row: dict, pin: dict, diff: str, folder: Path, *, base: bool = False, retry_build: Path | None = None
) -> dict:
    key = row["instance_id"]
    fingerprint = hashlib.sha256(diff.encode()).hexdigest()
    spec = spec_for(row)
    identity = {
        "instance_id": key,
        "base": row["base_commit"],
        "image": pin["digest"],
        "patch_sha256": fingerprint,
        "script_sha256": hashlib.sha256(evaluation_script(row).encode()).hexdigest(),
    }
    if pin.get("httpbin"):
        identity["httpbin"] = pin["httpbin"]
    dest = folder / "grade.json"
    if dest.exists():
        result = read(dest)
        if any(result.get(k) != v for k, v in identity.items()) or result.get("httpbin") != pin.get("httpbin"):
            raise ValueError("Frozen grade inputs changed")
        return result
    result = identity | {"status": "empty", "resolved": False}
    if retry_build is not None:
        result["build_retry"] = build_retry(retry_build, identity, evaluation_script(row))
    folder.mkdir(exist_ok=True, parents=True)
    if diff.strip() or base:
        with workspace(row, pin) as env:
            if not base:
                applied = pipe(env, ["git", "apply", "-"], diff.encode())
                if applied["returncode"]:
                    result.update(status="invalid", error=applied["output"][-500:])
                    write(dest, result)
                    return result
            command = ["bash", "-c", "exec 2>&1; export PIP_NO_INDEX=1 PIP_DISABLE_PIP_VERSION_CHECK=1; bash -s"]
            timeout = result["build_retry"]["timeout_seconds"] if retry_build is not None else 360
            run = pipe(env, command, evaluation_script(row).encode(), timeout=timeout)
        log = folder / "evaluation.log"
        log.write_bytes(run["output"].encode())
        prediction = {"instance_id": key, "model_name_or_path": "paired", "model_patch": diff}
        report = get_eval_report(spec, prediction, str(log), True)[key]
        write(folder / "official.json", report)
        if (
            run["returncode"] == 124
            or report.get("infra_failure")
            or not report["patch_successfully_applied"]
            or "error: patch failed:" in run["output"]
            or "error: corrupt patch" in run["output"]
        ):
            result.update(status="infra", error=report.get("infra_failure_reason", "unparseable or incomplete checks"))
        else:
            result.update(status="resolved" if report["resolved"] else "unresolved", resolved=bool(report["resolved"]))
    write(dest, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parquet", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--test-images", action="store_true", help="Calibrate stock Lite test images")
    parser.add_argument("--retry-build-from", type=Path, help="Prior grades for pre-test build failures only")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--calibrate", nargs="+")
    group.add_argument("--predictions", type=Path, nargs="+")
    args = parser.parse_args()
    if args.retry_build_from and (args.calibrate or args.retry_build_from.resolve() == args.out.resolve()):
        parser.error("A build retry requires frozen predictions and a distinct output directory")
    logging.disable(logging.INFO)
    if args.calibrate:
        rows = {
            r["instance_id"]: r
            for r in pq.read_table(args.parquet, filters=[("instance_id", "in", args.calibrate)]).to_pylist()
        }
        for key in args.calibrate:
            row = rows[key]
            pin = image_for(row, fixed=not args.test_images)
            original = grade(row, pin, "", args.out / key / "original", base=True)
            reference = grade(row, pin, row["patch"], args.out / key / "reference")
            print(key, original["status"], reference["status"], flush=True)
        return
    for folder in args.predictions:
        result = read(folder / "result.json")
        diff = (folder / "prediction.patch").read_bytes()
        if hashlib.sha256(diff).hexdigest() != result["patch_sha256"]:
            raise ValueError("Submission was modified since freezing")
        key = result["instance_id"]
        (row,) = pq.read_table(
            args.parquet,
            filters=[("instance_id", "=", key)],
            columns=[
                "instance_id",
                "base_commit",
                "repo",
                "image",
                "version",
                "eval_type",
                "eval_script",
                "log_parser",
                "FAIL_TO_PASS",
                "PASS_TO_PASS",
            ],
        ).to_pylist()
        if row["base_commit"] != result["revision"]:
            raise ValueError("Wrong revision")
        relative = Path(key) / result["arm"]
        prior = args.retry_build_from / relative if args.retry_build_from else None
        report = grade(row, result["pin"], diff.decode(), args.out / relative, retry_build=prior)
        print(key, result["arm"], report["status"], flush=True)


if __name__ == "__main__":
    main()
