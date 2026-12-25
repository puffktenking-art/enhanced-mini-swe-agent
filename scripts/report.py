"""Join inference metadata with independent harness reports. Never load prompts into the grader."""
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def compare_p21(run, cfg, current):
    """Only the grader can see the frozen reference. Never pass prior results to the agent."""
    from mini_pair import collect
    ids = cfg["ids"]
    base = run.parent / "20261214-165143-164752-full"
    left = "P2.1"
    right = "P2.2-A"
    added = {"a_lite"}
    skip = [f"未对比 {left}。缺少可核对的同题基线或配置不一致。", ""]
    try:
        old = read(base / "settings.json")
        if (any(old.get(k) != cfg.get(k) for k in ("profile", "variant", "isolation", "config"))
                or set(old["enabled"]) | added != set(cfg["enabled"])
                or set(old["enabled"]) & added
                or [i for i in old["ids"] if i in ids] != ids):
            return skip
        previous = collect(base, old)
        if any(read(base / i / "task.json") != read(run / i / "task.json")
               or previous[i]["models"] != current[i]["models"] for i in ids):
            return skip
    except (OSError, ValueError, KeyError):
        return skip
    rows = ["## 同题对比", "", f"对照组 [{left}](../{base.name}/report.md)，仅统计本次 {len(ids)} 题。"
            "费用统一按高峰费率估算。", ""]
    if ids != old["ids"]:
        rows += ["本轮是开发子集，不能用来估计完整解题率。", ""]
    rows += [f"|题目|{left} 通过|{right} 通过|请求变化|{left} 元|{right} 元|费用变化（元）|",
             "|---|---:|---:|---:|---:|---:|---:|"]
    def total(data):
        return {key: sum(data[i][key] for i in ids) for key in ("solved", "calls", "normalized")}
    for i in [*ids, None]:
        a, b = (previous[i], current[i]) if i else (total(previous), total(current))
        rows.append(f"|{i or '合计'}|{a['solved']}|{b['solved']}|{b['calls']-a['calls']:+d}|"
                    f"{a['normalized']:.5f}|{b['normalized']:.5f}|{b['normalized']-a['normalized']:+.5f}|")
    return [*rows, "", "## 本轮详情", ""]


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
    split_label = cfg.get("dataset_split", "dev").capitalize()
    rows = [f"|{split_label} 题目|内部自检|独立判分|目标测试通过|原有测试保持|请求|工具调用|容器检查|秒|估算费用（元）|",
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
    experiment = []
    if "manual" in cfg.get("enabled", []):
        enabled = set(cfg["enabled"])
        switches = [key for key in ("behavior", "reconcile", "refocus", "p21", "a_lite", "lean", "balance", "control_select")
                    if key in enabled]
        stages = {"": "P1", "behavior": "P2", "behavior,reconcile": "P3",
                  "behavior,reconcile,refocus": "P4", "behavior,p21": "P2.1", "behavior,p21,a_lite": "P2.2-A",
                  "behavior,p21,a_lite,lean": "P22Lean", "behavior,p21,a_lite,lean,balance": "P22Balance",
                  "behavior,p21,a_lite,lean,balance,control_select": "P22Control"}
        variant += " · " + stages.get(",".join(switches), "custom")
        experiment.append("附加开关 " + "、".join(["manual", *switches]))
    if cfg.get("isolation"):
        experiment.append("Git 隔离策略 " + cfg["isolation"])
    if cfg["config"].get("pricing") == "reference":
        experiment.append("代理费用按本地参考费率估算，实际费用以代理账单为准。")
    if graded == total and ("manual" in cfg.get("enabled", []) or cfg.get("profile") == "mini"):
        from mini_pair import collect
        usage = collect(run, cfg)
        cost = sum(r["normalized"] for r in usage.values())
        calls = sum(r["calls"] for r in usage.values())
        tokens = sum(r["tokens"] for r in usage.values())
        experiment += [f"统一高峰费率 ¥{cost:.6f}，共 {calls} 次模型请求，{tokens:,} tokens。", ""]
        unknown = sum(r["uncertain_fee"] for r in usage.values())
        if unknown:
            experiment += [f"另有扣费未知的失败请求，按高峰费率预留 ¥{unknown:.6f}，请核对账单。", ""]
        if "a_lite" in cfg.get("enabled", []) and "lean" not in cfg["enabled"]:
            experiment += compare_p21(run, cfg, usage)
    header = [f"# A7-Lite · {cfg['profile']} · {variant} · {cfg['config']['model']}", "",
              f"计划 {total} 题，已生成 {len(predictions)} 份预测，已判分 {graded} 题，解出 {solved} 题。"
              f"模型费用估算 ¥{price:.5f}。", ""]
    footer = ["", "内部自检只使用公开检查。独立判分以 SWE-bench 的 resolved 为准。"
              "模型费用依据缓存和时段估算，以平台账单为准。耗时不含后续独立判分。",
              "", "每题的 events.jsonl 记录工具输入输出、用量和快照。final.diff 为导出补丁。"]
    report = "\n".join(header + experiment + rows + footer) + "\n"
    print(report)
    (run / "report.md").write_text(report, encoding="utf-8")


if __name__ == "__main__":
    main()
