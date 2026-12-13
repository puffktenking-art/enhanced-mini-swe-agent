"""Join inference metadata with independent harness reports. Never load prompts into the grader."""
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("run", help="directory name under runs")
    args = p.parse_args()
    run = (ROOT / "runs" / args.run).resolve()
    if run.parent != (ROOT / "runs").resolve():
        p.error("Invalid run directory")
    summary = read(run / "summary.json")
    cfg = read(run / "settings.json")
    predictions = {r["instance_id"]: r["model_patch"] for r in
                   map(json.loads, (run / "predictions.jsonl").read_text(encoding="utf-8").splitlines())}
    reports = {}
    for path in (run / "logs").rglob("report.json"):
        for key, grade in read(path).items():
            if key in reports:
                raise ValueError("Ambiguous grading records")
            reports[key] = grade
    rows = ["|Dev 题目|内部自检|独立判分|目标测试通过|原有测试保持|请求|工具调用|容器检查|秒|估算费用（元）|",
            "|---|---|---|---|---|---:|---:|---:|---:|---:|"]
    solved = graded = 0
    for r in summary["results"]:
        name = r["instance_id"]
        patch = predictions[name].encode()
        if hashlib.sha256(patch).hexdigest() != r["sha256"] or patch != (run / name / "final.diff").read_bytes():
            raise ValueError("Patch mismatch for " + name)
        grade = reports.get(name, {})
        labels = []
        for label in ("FAIL_TO_PASS", "PASS_TO_PASS"):
            stats = grade.get("tests_status", {}).get(label)
            if stats is None:
                labels.append("—")
            else:
                ok = len(stats["success"])
                labels.append(f"{ok}/{ok+len(stats['failure'])}")
        if not patch:
            verdict = "空补丁"
            graded += 1
        elif grade.get("infra_failure"):
            verdict = "环境异常"
        elif "resolved" in grade:
            verdict = "通过" if grade["resolved"] else "未解"
            solved += int(grade["resolved"])
            graded += 1
        else:
            verdict = "待判分"
        rows.append(f"|[{name}]({name}/final.diff)|{r.get('verification', 'NONE')}|{verdict}|{'|'.join(labels)}|"
                    f"{r['calls']}|{r['tool_calls']}|{r.get('test_executions', 0)}|{r['seconds']:.1f}|{r['estimated_cny']:.5f}|")
    total = len(cfg["ids"])
    price = summary["estimated_cny"]
    variant = cfg.get("variant", "v0")
    header = [f"# A7-Lite · {cfg['profile']} · {variant} · {cfg['config']['model']}", "",
              f"计划 {total} 题，已生成 {len(predictions)} 份预测，已判分 {graded} 题，解出 {solved} 题。"
              f"模型费用估算 ¥{price:.5f}。", ""]
    footer = ["", "内部自检只使用公开检查。独立判分以 SWE-bench 的 resolved 为准。"
              "模型费用依据缓存和时段估算，以平台账单为准。耗时不含后续独立判分。",
              "", "每题的 events.jsonl 记录工具输入输出、用量和快照。final.diff 为导出补丁。"]
    report = "\n".join(header + rows + footer) + "\n"
    print(report)
    (run / "report.md").write_text(report, encoding="utf-8")


if __name__ == "__main__":
    main()
