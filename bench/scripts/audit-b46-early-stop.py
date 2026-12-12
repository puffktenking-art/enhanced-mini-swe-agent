"""Audit saved B4.6 stop decisions without running new model calls."""

import json
from collections import Counter
from pathlib import Path

root = Path("D:/projects/nlp")
run = root / "bench/runs/mini-b42-b46-v1-ten-01"
output = root / "reports/b46-early-stop-20261212"
output.mkdir(parents=True, exist_ok=True)
rows = []
for path in sorted(run.glob("*/b42/trajectory.json")):
    data = json.loads(path.read_text(encoding="utf-8"))
    info = data["info"]
    state = info.get("b46", {})
    tests = state.get("tests", [])
    reason = data["messages"][-1].get("content", "") if info["exit_status"] else "尚无退出记录"
    histories = [entry for session in state.get("sessions", []) for entry in session["history"]]
    rows.append({"issue": path.parent.parent.name, "exit": info["exit_status"] or "运行中/未完整结束",
                 "calls": info["model_stats"]["api_calls"], "reason": reason[:200],
                 "recorded_tests": len(tests), "patch_hashes": [t["patch_hash"] for t in tests],
                 "test_commands": [t["command"] for t in tests],
                 "last_budget": histories[-1]["decision"]["remaining_budget"] if histories else {},
                 "source_trajectory": str(path)})
counts = dict(Counter(r["reason"] for r in rows if r["exit"] == "B46Stopped"))
lines = ["# 4.6早停诊断与接入修正", "", "输入是mini-b42-b46-v1-ten-01已保存轨迹。未调用API、未重跑题目或改写原结果。",
         "注意官方评测目前保存的是9题报告，astroid-1196有续跑记录；应等本轮结束后重新合并评测，不能把现有报告当十题最终结果。", "",
         "| 题目 | 退出 | 调用 | 已记录测试 | 原因 |", "|---|---|---:|---:|---|"]
for r in rows:
    lines.append(f"| {r['issue']} | {r['exit']} | {r['calls']} | {r['recorded_tests']} | {r['reason'][:85]} |")
lines += ["", f"已记录B46Stopped：{counts}。", "",
          "## 确认存在的问题", "",
          "1. 同一失败指纹跨不同补丁累计。marshmallow-1359、pydicom-1694、901、astroid-1333均可见不同patch_hash；错误文字重复后原规则会停止，但实际上新修复仍在进行。1694只用5次调用就因此停止。这个停止不能用来证明继续修复没有价值。",
          "2. 接入层每次识别到测试都调用patch_ready；原控制器按纯生产补丁hash判重，第二次出现就停止。1343、1139、1256触发这个规则。它不能区分新增诊断、换测试、修复测试脚本和无进展死循环。某些重复确实没有进展，但仅有hash重复不足以认定应该退出。",
          "3. stopped路径强制空submission，因此早停同时增加了空补丁数量。不能把运行更快/更省钱当修复效率提升。应保留working-tree.diff诊断，但不自动把未通过可见测试的中间修改当成功补丁。",
          "4. 这些题也存在真实的模型错误编辑，很多测试报SyntaxError/IndentationError。修正早停只会给继续纠错的机会，不能保证它们能修复。",
          "5. 原控制器用于团队明确的候选修复轮次；mini会交错编辑、复现、修改辅助测试。接入时把每次测试机械当成新补丁轮次，是适配粒度问题。", "",
          "## 已实施修正", "",
          "保留现有RepairController默认行为。RepairSession增加可选参数：patch_ready(deduplicate_candidate=...)和test_result(failure_scope=...)；旧调用默认行为不变。mini接入选择以下行为：",
          "- 不在测试结果出来前，只因生产补丁hash见过就结束任务。",
          "- 将当前生产diff、改动/新增Python文件内容（含辅助测试）、测试命令、返回码和失败输出一起用于识别同一失败状态。改补丁、换测试或修改测试输入，不继承旧状态的失败次数。",
          "- 对无关的运行耗时与内存地址做归一化，保留真实错误类型、断言内容和代码位置。",
          "- 同一状态同一失败前两次提供反馈，累计第三次才停止；模型250次/$3预算和环境错误立即退出仍保留。不是把所有停止条件关闭。",
          "- 仍记录并调用原Session的测试、诊断、搜索和控制器决策，V1算法、上下文去重开关均未改变。",
          "新轨迹info.b46.policy_version为state_scoped_failures_v2，max_same_state_failures为3；每次测试记录source_state_hash、same_state_failure_count与test_decision，便于复核。旧结果不会被更新。", "",
          "## 验证与下一步", "",
          "本地隔离Git仓库覆盖：不同补丁产生相同错误仍能继续；同补丁换测试不误停；同补丁修改未跟踪辅助测试不误停；真正不变的失败三次后停止；原有B模块默认规则保持通过。未启动付费实验。",
          "建议先用新RunName跑两题验证，不立即再跑十题。已有1196续跑仍保留原加载版本；只有新启动的进程使用新接入策略。",
          "运行入口不变：run-mini-b42-b46-v1.ps1。新实验必须使用如mini-b42-b46-v1-stopfix-pair-01的新RunName。不要混入-DeduplicateContext，否则无法单独判断早停修正效果。"]
(output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
(output / "audit.json").write_text(json.dumps({"stop_reasons": counts, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({"stop_reasons": counts, "recorded_tasks": len(rows)}, ensure_ascii=False))
print(output)
