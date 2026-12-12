"""Run one paired Dev experiment at a time, preserving the original B+C runner."""

import os
import subprocess
from datetime import datetime
from pathlib import Path

import typer
from b42_scoring import csv_table
from b42_sources import DATA, ROOT, read, sha, write
from light_audit import audit
from mini_c_only import PROJECT, configuration
from run_bc import run_case

from minisweagent.enhanced.repository.v4.navigation import LIGHT

BASE = ROOT / "bench/runs/b42-light-dev4"
CASES = {
    1: "pydicom__pydicom-1694",
    2: "marshmallow-code__marshmallow-1359",
    3: "pydicom__pydicom-1413",
    4: "pylint-dev__astroid-1333",
}
ARMS = {"E0": "C-only", "E1": "V1", "E2": LIGHT}
WSL = ["wsl.exe", "-d", "docker-d", "--cd", "/mnt/d/projects/nlp", "--"]


def wsl_path(path: Path) -> str:
    return "/mnt/d/projects/nlp/" + path.resolve().relative_to(ROOT.resolve()).as_posix()


def check_image(image: str) -> str:
    return subprocess.check_output(
        [*WSL, "docker", "image", "inspect", "--format", "{{.Id}}", image], text=True, timeout=60
    ).strip()


def run_one(folder: Path, issue: str, arm: str) -> None:
    dest = folder / issue / arm
    if (dest / "result.json").is_file():
        print(f"Already completed. No further calls. {dest}")
        return
    if dest.exists():
        raise ValueError(f"Interrupted run preserved in {dest}. Inspect before starting another round.")
    if not os.getenv("OPENAI_API_KEY"):
        raise ValueError("Missing OPENAI_API_KEY. Check the existing D-drive nlp configuration.")
    item = next(t for t in read(ROOT / "bench/scripts/lite-dev-10.json") if t["instance_id"] == issue)
    config = configuration()
    sources = [
        *sorted((PROJECT / "src/minisweagent/enhanced").rglob("*.py")),
        Path(__file__),
        Path(__file__).with_name("run_bc.py"),
        Path(__file__).with_name("mini_c_only.py"),
        PROJECT / "src/minisweagent/agents/default.py",
        PROJECT / "src/minisweagent/environments/wsl_docker.py",
    ]
    lock = {
        "task_sha256": sha(Path(item["task"])),
        "image_id": check_image(item["image"]),
        "config": config,
        "source_sha256": {p.relative_to(PROJECT).as_posix(): sha(p) for p in sources},
    }
    manifest = folder / issue / "protocol.json"
    if manifest.exists() and read(manifest) != lock:
        raise ValueError(f"Different settings or source. Keep prior results and use a new round: {manifest}")
    if not manifest.exists():
        write(manifest, lock)
    print(
        f"One paid run only: {issue} {arm}, {config['model']['model_name']}, limit USD {config['agent']['cost_limit']}"
    )
    run_case("Run", ARMS[arm], issue, dest)


def classify(report: dict, issue: str) -> str:
    for field, label in [
        ("resolved_ids", "resolved"),
        ("empty_patch_ids", "empty"),
        ("error_ids", "error"),
        ("infra_failure_ids", "infra"),
        ("ambiguous_failure_ids", "ambiguous"),
        ("unresolved_ids", "unresolved"),
    ]:
        if issue in report.get(field, []):
            return label
    raise ValueError(f"No final evaluation for {issue}")


def evaluate(dest: Path, issue: str, arm: str) -> None:
    pred = dest / "predictions.jsonl"
    if not (dest / "result.json").is_file():
        print(f"Skip {arm}: no completed Run.")
        return
    entry = read(pred)
    settings = read(dest / "settings.json")
    if (
        entry["instance_id"] != issue
        or settings["instance_id"] != issue
        or settings["variant"] != ARMS[arm]
        or settings["stage"] != "Run"
        or entry["model_name_or_path"] != "mini-bc-" + ARMS[arm]
        or entry["model_patch"].encode() != (dest / "prediction.patch").read_bytes()
    ):
        raise ValueError("Prediction does not match recorded issue, variant or patch.")
    score = dest / "grade.json"
    digest = sha(pred)
    if score.exists():
        if read(score)["sha256"] != digest:
            raise ValueError("Saved grade belongs to different predictions")
        print(f"Already graded: {arm} {read(score)['status']}")
        return
    if not entry["model_patch"].strip():
        write(score, {"sha256": digest, "status": "empty"})
        return
    if check_image(settings["image"]) != read(dest.parent / "protocol.json")["image_id"]:
        raise ValueError("Different Docker image since generation")
    grade_prediction(pred, issue, arm, score)


def grade_prediction(pred: Path, issue: str, arm: str, score: Path) -> None:
    digest = sha(pred)
    run_id = "b42light-" + arm.lower() + "-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    reports = score.parent / "reports" / run_id
    reports.mkdir(parents=True)
    cmd = [
        *WSL,
        "/mnt/d/projects/nlp/A7_runtime/.venv/bin/python",
        "-m",
        "swebench.harness.run_evaluation",
        "--dataset_name",
        wsl_path(DATA / "swe-bench-lite-dev.jsonl"),
        "--split",
        "dev",
        "--predictions_path",
        wsl_path(pred),
        "--instance_ids",
        issue,
        "--max_workers",
        "1",
        "--run_id",
        run_id,
        "--report_dir",
        wsl_path(reports),
    ]
    print(f"Grading {issue} {arm} with local Dev harness. Log: {reports / 'evaluation.log'}")
    with (reports / "evaluation.log").open("wb") as log:
        subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, check=True)
    (report_path,) = reports.glob("*.json")
    report = read(report_path)
    status = classify(report, issue)
    write(
        score,
        {
            "sha256": digest,
            "status": status,
            "report": str(report_path),
            "run_id": run_id,
            "reason": report.get("failure_reasons", {}).get(issue),
        },
    )
    print(f"{arm} {status}")


def compare_light(control: dict, light: dict) -> str:
    scored = {"resolved", "unresolved", "empty"}
    if control["grade"] not in scored or light["grade"] not in scored:
        return "待配对或核查"
    passed = control["grade"] == "resolved", light["grade"] == "resolved"
    verdict = {
        (False, True): "救回",
        (True, False): "退步",
        (True, True): "都通过",
        (False, False): "都没通过",
    }[passed]
    return f"{verdict} ({light['cost_usd'] - control['cost_usd']:+.4f} USD)"


def summarize(folder: Path) -> None:
    rows = []
    pairs = [
        "## 逐题比较",
        "",
        "括号内为 E2 减去对照组的费用，负数表示节省。空补丁计为未通过。判分异常或缺少结果时暂不比较。",
        "",
        "|题号|Light 相对 C-only（E0）|Light 相对 V1 完整版（E1）|",
        "|---|---|---|",
    ]
    md = [
        "# V1-Light 开发题对照",
        "",
        "每个格子对应同一道题的一次独立运行。E0 只用 C，E1 加入 V1 完整上下文，E2 换成 V1-Light。",
        "",
        "|题号|题目|组别|判分|提示 tokens|总输入 tokens|调用数|费用 USD|",
        "|---|---|---|---|---|---|---|---|",
    ]
    for case, issue in CASES.items():
        for arm, variant in ARMS.items():
            dest = folder / issue / arm
            data = read(dest / "result.json") if (dest / "result.json").exists() else {}
            grade = read(dest / "grade.json") if (dest / "grade.json").exists() else {}
            status = grade.get("status", "pending" if data else "interrupted" if dest.exists() else "-")
            if grade and grade["sha256"] != sha(dest / "predictions.jsonl"):
                status = "changed"
            if data and (not data.get("hint_verified") or data["b42_injected"] != (arm != "E0")):
                status = "check-injection"
            row = {
                "case": case,
                "issue": issue,
                "arm": arm,
                "grade": status,
                "hint_tokens": data.get("hint_tokens", ""),
                "input_tokens": data.get("input_tokens", ""),
                "calls": data.get("calls", ""),
                "cost_usd": round(data["cost_usd"], 6) if data else "",
            }
            md.append("|" + "|".join(str(x) for x in row.values()) + "|")
            rows.append(
                row
                | {
                    "variant": variant,
                    "exit": data.get("exit_status", ""),
                    "nonempty": data.get("nonempty", ""),
                    "output_tokens": data.get("output_tokens", ""),
                    "reason": grade.get("reason", ""),
                    "folder": str(dest),
                }
            )
            if data:
                print(f"#{case} {arm}: {status} | calls {row['calls']} | USD {row['cost_usd']}")
        full, light = folder / issue / "E1/retrieval.json", folder / issue / "E2/retrieval.json"
        if full.exists() and light.exists() and read(full)["context"] != read(light)["context"]:
            raise ValueError(f"E1/E2 retrieval mismatch: {issue}")
        e0, e1, e2 = rows[-3:]
        pairs.append(f"|{case}|{compare_light(e0, e2)}|{compare_light(e1, e2)}|")
    md += [
        "",
        "pending 等待判分，resolved 通过，unresolved 未通过，empty 空补丁。infra、ambiguous、error 请查看原始报告。"
        "遇到 interrupted、changed 或 check-injection 先核查该轮记录。只有已运行的组才有调用与费用数据。",
        "",
        *pairs,
    ]
    folder.mkdir(parents=True, exist_ok=True)
    csv_table(folder / "paired.csv", rows)
    (folder / "report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(folder / "report.md")


def main(stage: str, case: int, arm: str, number: int) -> None:
    stage, arm = stage.lower(), arm.upper()
    if case not in CASES or arm not in (*ARMS, "ALL") or not 1 <= number <= 9999:
        raise ValueError("Choose case 1..4 and arm E0/E1/E2")
    folder = BASE / f"round-{number}"
    issue = CASES[case]
    if stage == "list":
        print(CASES, ARMS)
        print(r"Example: .\light.cmd Preview 1  /  .\light.cmd Run 1 E2  /  .\light.cmd Eval 1")
    elif stage == "check":
        audit(BASE / "offline")
    elif stage == "preview":
        for group in ("E1", "E2"):
            dest = BASE / "preview" / issue / group / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            run_case("Check", ARMS[group], issue, dest)
            print(dest / "hints.txt")
            if group == "E2":
                print((dest / "hints.txt").read_text(encoding="utf-8"))
    elif stage == "smoke":
        run_case("Smoke", LIGHT, CASES[2])
    elif stage in {"run", "eval", "report"}:
        if stage == "run":
            if arm not in ARMS:
                raise ValueError("Choose exactly one arm for a paid run.")
            run_one(folder, issue, arm)
        if stage == "eval":
            for group in ARMS if arm == "ALL" else [arm]:
                evaluate(folder / issue / group, issue, group)
        summarize(folder)
    else:
        raise ValueError("Unknown stage")


if __name__ == "__main__":
    typer.run(main)
