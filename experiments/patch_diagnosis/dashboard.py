"""Render C's standalone, offline dashboard from frozen artifacts."""

import argparse
import json
from html import escape
from pathlib import Path

ARMS = {"full": "完整 C", "no_patch_plan": "关闭补丁规划", "raw_log": "使用原始日志"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def table(headers, rows):
    head = "".join(f"<th scope='col'>{escape(s)}</th>" for s in headers)
    body = "".join("<tr>" + "".join(f"<td>{escape(str(v))}</td>" for v in row) + "</tr>" for row in rows)
    return f"<div class='scroll'><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"


def render(development: Path, replay: Path, grading: Path, output: Path, recovery: Path | None = None):
    manifest, stats, demo = read(development / "manifest.json"), read(development / "summary.json"), read(replay / "demo.json")
    audit = read(development / "proposal-audit.json")["summary"]
    official = read(grading / "summary.json")
    versions = demo["versions"]
    events = [json.loads(line) for line in (replay / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    first_diff = (replay / next(e["diff_ref"] for e in events if e["event"] == "apply")).read_text(encoding="utf-8")
    final_diff = (replay / "final.patch").read_text(encoding="utf-8")
    steps = [("base", "基线", versions["base"], ""), ("P1", "P1", versions["p1"]["revision"], first_diff),
             ("P2", "P2", versions["p2"]["revision"], final_diff),
             ("restored_P1", "恢复 P1", versions["p1"]["revision"], first_diff),
             ("restored_P2", "恢复 P2", versions["p2"]["revision"], final_diff)]
    snapshots = []
    for key, label, rev, diff in steps:
        tests = demo["visible_tests"][key]
        passed = sum(v == "PASSED" for v in tests.values())
        rows = [[name.split("::")[-1], "通过" if status == "PASSED" else "失败"] for name, status in tests.items()]
        evidence = ""
        if key in ("P1", "restored_P1"):
            evidence = "<p>诊断证据</p><pre>" + escape("\n".join(demo["diagnosis"]["evidence"])) + "</pre>"
        patch_html = escape(diff or "基线内容").replace(" \n", "&#32;\n")
        snapshots.append(f"<details><summary><strong>{label}</strong><code>{rev[:9]}</code><span>{passed}/3 通过</span></summary>"
                         + table(["可见测试", "状态"], rows) + evidence + "<p>相对基线的补丁</p><pre>"
                         + patch_html + "</pre></details>")
    totals = table(["配置", "可应用", "可见全过", "可见及留出全过", "重提初稿", "输入 / 输出 Token"],
                   [[label, f"{stats[k]['applied']}/8", f"{stats[k]['next_round_effective']}/8",
                     f"{stats[k]['resolved_dev']}/8", audit[k]["replayed_p1"],
                     f"{stats[k]['input_tokens']} / {stats[k]['output_tokens']}"] for k, label in ARMS.items()])
    cases = []
    for name in manifest["cases"]:
        rows = []
        for mode, label in ARMS.items():
            row = read(development / name / mode / "result.json")
            verdict = "通过可见及留出测试" if row["resolved_dev"] else "仅通过可见测试" if row["next_round_effective"] else "未解决"
            rows.append([label, verdict, row["error"] or ("已应用" if row["applied"] else "保留初稿")])
        cases.append("<details><summary><strong>" + escape(name) + "</strong></summary>" + table(["配置", "结果", "候选记录"], rows) + "</details>")
    grading_table = table(["配置", "官方 resolved", "补丁应用"], [
        [label, "是" if official[k]["resolved"] else "否", "成功" if official[k].get("patch_successfully_applied") else "失败"]
        for k, label in ARMS.items()])
    extra = ""
    if recovery:
        data = read(recovery)
        extra = (f"<section id='retry'><h2>候选被拒后再修改一次</h2><p>完整 C 的 {data['eligible']} 个候选符合触发条件。"
                 f"每题额外调用模型一次，改写已核对的函数。{data['applied']} 个候选可应用，"
                 f"{data['resolved_dev']} 个通过所有可见及留出测试。</p>")
        extra += table(["任务", "候选", "可见通过", "留出通过"], [
            [r["task"], "已应用" if r["applied"] else "被拒", f"{list(r['visible'].values()).count('PASSED')}/3",
             f"{list(r['holdout'].values()).count('PASSED')}/3"] for r in data["rows"] if r["eligible"]]) + "</section>"
    template = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")
    output.parent.mkdir(parents=True, exist_ok=True)
    page = template.replace("{{snapshots}}", "".join(snapshots)).replace("{{totals}}", totals)
    page = page.replace("{{retry_link}}", '<a href="#retry">额外补救</a>' if recovery else "")
    output.write_text(page.replace("{{cases}}", "".join(cases)).replace("{{official}}", grading_table).replace("{{extra}}", extra),
                      encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("development", "replay", "grading", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--recovery", type=Path)
    args = parser.parse_args()
    render(args.development, args.replay, args.grading, args.output, args.recovery)
