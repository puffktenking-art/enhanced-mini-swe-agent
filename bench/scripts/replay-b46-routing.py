"""Replay saved visible failures without executing commands, models, or containers."""

import argparse
import hashlib
import json
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from minisweagent.enhanced.repair.failure_routing import route_failure


def replay(workspace: Path, runs: list[str], output: Path) -> dict:
    rows, inputs = [], []
    for run in runs:
        for path in sorted((workspace / "bench/runs" / run).glob("*/b42/trajectory.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            info = data["info"]
            inputs.append({"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
            known = {hit["path"] for hit in info.get("b42", {}).get("context", {}).get("hits", [])}
            execution_root = info.get("config", {}).get("environment", {}).get("cwd", "/testbed")
            for number, test in enumerate(info.get("b46", {}).get("tests", []), 1):
                if not test.get("passed"):
                    route = route_failure(test["command"], test.get("visible_output", ""),
                                          known_paths=known, execution_root=execution_root)
                    rows.append({"run": run, "instance_id": path.parent.parent.name, "test": number,
                                 "command": test["command"], "output": test.get("visible_output", ""),
                                 "known_paths": sorted(known), "execution_root": execution_root,
                                 "old_search_executed": "retrieval" in test,
                                 "old_post_test_action": test.get("test_decision", {}).get("action"),
                                 "route": asdict(route) | {"request_retrieval": route.request_retrieval}})
                # Only earlier search outputs enter the next event's known set.
                known.update(hit["path"] for hit in test.get("retrieval", {}).get("hits", []))
    if not inputs:
        raise ValueError("No saved trajectories found for the requested runs")
    fixture = workspace / "mini-swe-agent/tests/enhanced/data/failure-routing-cases.json"
    checks = []
    for case in json.loads(fixture.read_text(encoding="utf-8")):
        matches = [r for r in rows if all(r[k] == case[k] for k in ("run", "instance_id", "test"))]
        if case["run"] not in runs:
            continue
        actual = matches[0]["route"] if matches else {}
        checks.append(case | {"actual_kind": actual.get("kind"), "actual_action": actual.get("action"),
                              "matches": actual.get("kind") == case["kind"] and actual.get("action") == case["action"]})
    snapshot = json.loads((workspace / "reports/b46-routing-20261212/v1-before.sha256.json").read_text(encoding="utf-8"))
    hashes = {name: hashlib.sha256((workspace / "mini-swe-agent" / name).read_bytes()).hexdigest() for name in snapshot}
    result = {"policy_version": "failure_routing_v3", "model_api_calls": 0, "commands_executed": 0,
              "inputs": inputs, "failed_events": len(rows), "trajectories": len(inputs),
              "issues_with_failed_events": len({r["instance_id"] for r in rows}),
              "kind_counts": dict(Counter(r["route"]["kind"] for r in rows)),
              "action_counts": dict(Counter(r["route"]["action"] for r in rows)),
              "old_searches_executed": sum(r["old_search_executed"] for r in rows),
              "old_searches_replaced_by_local_route": sum(r["old_search_executed"] and not r["route"]["request_retrieval"] for r in rows),
              "manual_checks": checks, "manual_check_count": len(checks), "manual_matches": sum(c["matches"] for c in checks),
              "v1_files_unchanged": hashes == snapshot, "v1_sha256": hashes, "events": rows}
    if (output / "tests.xml").is_file():
        suites = ET.parse(output / "tests.xml").getroot().findall("testsuite")
        result["local_tests"] = {name: sum(int(s.get(name, 0)) for s in suites)
                                 for name in ("tests", "failures", "errors", "skipped")}
    output.mkdir(parents=True, exist_ok=True)
    (output / "replay.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# 4.6 失败分流：历史轨迹离线验证", "",
             "本次不执行轨迹命令，不调用模型/API，不启动 Docker 或十题实验。旧轨迹保持原样。", "",
             "## 范围和结果", "",
             f"读取 {len(inputs)} 份轨迹，回放 {len(rows)} 个已记录失败测试节点。两道题多次失败占比较高，不是独立题目样本。", "",
             "| 分类 | 失败节点数 |", "|---|---:|"]
    names = {"source_syntax": "生产代码语法/缩进错误", "known_location": "已有候选文件中的运行错误",
             "test_setup": "测试命令或输入准备错误", "test_syntax": "复现脚本语法错误",
             "new_location": "候选之外的新源码位置", "unknown": "证据不足", "environment": "明确的设施故障",
             "import_unresolved": "导入失败但原因未明", "behavior_failure": "只有断言失败，没有生产代码栈帧"}
    lines += [f"| {names.get(kind, kind)} ({kind}) | {count} |" for kind, count in result["kind_counts"].items()]
    lines += ["", f"旧轨迹在这些节点实际执行重搜 {result['old_searches_executed']} 次；按新分流，有 {result['old_searches_replaced_by_local_route']} 次会改为局部修复、修测试或继续诊断。",
              f"新分流动作计数：{result['action_counts']}。", "",
              f"独立写入的人工阅读检查点：{result['manual_matches']}/{len(checks)} 个与预期分类/动作一致。它们是开发检查点，不是盲测，也不等于通用分类准确率。", "",
              f"4.2 源码与初始接入文件逐个 SHA256 对照：{'全部未变' if result['v1_files_unchanged'] else '有变化，需检查'}。", "",
              f"真实本地工具链及相关回归测试：{result.get('local_tests', '尚未写入测试报告')}。", "",
              "## 人工检查案例", "", "| 运行 | 题目 | 测试序号 | 预期分类 | 实际分类 | 一致 |", "|---|---|---:|---|---|---|"]
    lines += [f"| {c['run']} | {c['instance_id']} | {c['test']} | {c['kind']} | {c['actual_kind']} | {c['matches']} |" for c in checks]
    lines += ["", "## 验证边界", "",
              "回放只检验当时日志应如何分流，不能重建未保存的每个中间源码版本，也不声称已向历史模型补发新源码窗口。新窗口由真实本地集成测试检查。",
              "已知位置集合只使用初始候选及该节点以前的检索结果，未读取参考答案、隐藏测试、最终补丁或当前节点之后的信息。它反映旧轨迹当时所见上下文，不是新策略运行后必然产生的上下文。",
              "这里的已知位置按文件判定，不声称已找到正确函数或根因；同文件内的错误先提供真实源码窗口。后续如需函数级动作选择，应单独验证。",
              "本样本中没有出现的分支不能声称由历史记录验证，需看补充的本地测试。候选之外的栈帧只触发补读搜索，不被当作根因证明。",
              "未重新生成补丁或运行官方评测，不能从本报告推算救回题数、通过率、节省 token 或真实运行时间。后续须固定同版4.2与上下文，再比较加/不加4.6。", ""]
    (output / "report.md").write_text("\n".join(lines), encoding="utf-8")
    return {k: result[k] for k in ("failed_events", "trajectories", "kind_counts", "action_counts", "old_searches_executed",
                                  "old_searches_replaced_by_local_route", "manual_matches", "manual_check_count", "v1_files_unchanged")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="append")
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    workspace = Path(__file__).resolve().parents[2]
    result = replay(workspace, args.run or ["mini-b42-b46-v1-ten-01", "mini-b42-b46-v1-stopfix-pair-01"],
                    args.output_dir or workspace / "reports/b46-routing-20261212")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not result["v1_files_unchanged"] or result["manual_matches"] != result["manual_check_count"]:
        raise SystemExit(1)
