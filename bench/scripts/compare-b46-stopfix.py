"""Compare saved V1, original B4.6 integration, and stop-fix snapshots."""

import json
from datetime import datetime
from pathlib import Path

root = Path("D:/projects/nlp")
run_names = {"v1": "b42-v1-ten-250-20261211", "old46": "mini-b42-b46-v1-ten-01",
             "fixed46": "mini-b42-b46-v1-stopfix-pair-01"}
ids = ["marshmallow-code__marshmallow-1343", "pydicom__pydicom-1694"]
out = root / "reports/b46-stopfix-pair-20261212"
out.mkdir(parents=True, exist_ok=True)
snapshot = {"read_time": datetime.now().isoformat(), "runs": {}}
for label, run_name in run_names.items():
    run = root / "bench/runs" / run_name
    report = json.loads(next((run / "reports").glob("*-b42.json")).read_text(encoding="utf-8"))
    group = {}
    for name in ids:
        path = run / name / "b42/trajectory.json"
        d = json.loads(path.read_text(encoding="utf-8"))
        info = d["info"]
        b = info.get("b46", {})
        previous = info["b42"]["context"]["hits"]
        queries = []
        for number, test in enumerate(b.get("tests", []), 1):
            if "retrieval" not in test:
                continue
            context = test["retrieval"]
            old_keys = [(h["path"], h["symbol"], h["start_line"]) for h in previous]
            new_keys = [(h["path"], h["symbol"], h["start_line"]) for h in context["hits"]]
            focus_file = "src/marshmallow/schema.py" if "marshmallow" in name else "pydicom/dataset.py"
            queries.append({"after_test": number, "test": test["command"], "feedback": test.get("feedback"),
                            "candidate_order_changed": old_keys != new_keys,
                            "new_candidates": len(set(new_keys) - set(old_keys)),
                            "focus_file_present": any(h["path"] == focus_file for h in context["hits"]),
                            "focus_parse_errors": [s for s in context["parse_errors"] if s.startswith(focus_file + ":")],
                            "top3": context["hits"][:3]})
            previous = context["hits"]
        verdict = "通过" if name in report["resolved_ids"] else "空补丁" if name in report["empty_patch_ids"] else "未通过"
        pred = run / name / "b42/predictions.jsonl"
        completed_now = bool(info["exit_status"]) and pred.exists()
        group[name] = {"exit": info["exit_status"] or "当前重跑未结束", "last_exit_text": d["messages"][-1].get("content", "")[:250],
                       "calls": info["model_stats"]["api_calls"], "cost": info["model_stats"]["instance_cost"],
                       "current_complete": completed_now, "saved_official_verdict": verdict,
                       "official_verdict_current": verdict if completed_now else "报告属于前次已结束尝试，当前重跑未评测",
                       "policy_version": b.get("policy_version"), "config": info["config"],
                       "tests": b.get("tests", []), "queries": queries,
                       "histories": b.get("sessions", []),
                       "container_errors": sum(m["role"] == "tool" and "No such container" in (m.get("content") or "") for m in d["messages"])}
    snapshot["runs"][label] = group
    (out / f"{label}.official-report.snapshot.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

for name in ids:
    for other in ("old46", "fixed46"):
        for section in ("agent", "model", "environment"):
            a = dict(snapshot["runs"]["v1"][name]["config"][section])
            b = dict(snapshot["runs"][other][name]["config"][section])
            a.pop("output_path", None)
            b.pop("output_path", None)
            assert a == b

fixed = snapshot["runs"]["fixed46"]
m = fixed[ids[0]]
assert m["current_complete"] and m["saved_official_verdict"] == "通过"
q = m["queries"]
lines = ["# V1、旧4.6、修正后4.6：两题对比", "", f"读取时间：{snapshot['read_time']}。只读保存结果，未调用API或重跑。",
         "配置逐项核对一致：V1 issue_graph、完整上下文、250次/$3、同模型与环境参数。上下文去重未启用。", "",
         "## 已保存的结果", "", "| 题目 | V1 | 旧4.6 | 修正后4.6 |", "|---|---|---|---|"]
for name in ids:
    cells = []
    for label in run_names:
        r = snapshot["runs"][label][name]
        cells.append(f"{r['official_verdict_current']}；{r['calls']}次，${r['cost']:.4f}")
    lines.append(f"| {name} | " + " | ".join(cells) + " |")
lines += ["", "1694的首次完整评测报告是空补丁；随后该题目录被续跑脚本清理并重建，当前轨迹和首次报告不属于同一次尝试。原首次完整轨迹已不在当前路径，不能重建其精确早停原因、调用和重搜次数。本报告不把当前重跑计数误当首次结果，也不擅自启动评测。", "",
          "## 是否还有误触发早停", "",
          f"1343修正前119次因candidate patch was already tried退出；修正后{m['calls']}次正常Submitted并正式通过。没有B46Stopped。可见测试{len(m['tests'])}次，最后一次通过。",
          "修正后相同patch_hash和source_state_hash的失败计数出现1→2后仍继续；代码变化后计数回到1。例如第4/5次、第6/7次、第8/9次测试。说明没有再发生第二次相同状态就退出，改补丁也不再继承旧失败计数。此题未出现第三次完全相同状态，因此不能凭这一轨迹检验三次停止是否触发；那部分由本地测试覆盖。",
          "1694当前重跑已经出现同一生产补丁、不同辅助测试状态的前两次失败，两次都记为1并重搜，尚未停止；这支持状态范围修正已生效，但最终结论需等该次结束。", "",
          "## 失败后是否真的重新定位", "",
          f"1343共{len(q)}次失败重搜，全部有feedback和retrieval记录；其中{sum(x['candidate_order_changed'] for x in q)}次候选身份/顺序较前一轮变化，{sum(not x['candidate_order_changed'] for x in q)}次没有变化。",
          f"{sum(not x['focus_file_present'] for x in q)}/{len(q)}次重搜未返回schema.py片段，多次parse_errors明确记录该文件语法/缩进错误。第3次重搜返回schema.py内的同名_invoke_field_validators，但那时符号已变成模块级函数，不能直接算作正确类方法的新命中。",
          "这里要区分重搜已执行和重搜有效：由于当前build_index遇到SyntaxError会跳过该文件，刷新后可能把最该修的文件从候选中丢掉。模型仍可通过普通shell读文件并自行修复；不能把最终通过全部归功于新的定位结果。",
          "当前1694重跑的前几轮也出现dataset.py语法错误、重搜中没有dataset.py片段，提示同一缺陷仍存在。", "",
          "## 是否救回V1失败题", "",
          "你的指标是合理的：4.6应以固定V1失败集上的救回率为主要指标，同时检查V1成功题是否被破坏，以及额外费用。不是只统计早停变少或重搜变多。",
          "相对固定的V1十题运行，1343从失败变成正式通过，是一个观察到的救回案例；但V1该次失败有容器丢失，而更早的V1两题实验同题曾15次通过。因此不能说这是V1稳定做不到、4.6独有的新能力，也不能由一个案例证明因果提升。",
          "本轮两题首次完整官方结果是1通过、1空补丁。当前1694又在重跑，不能把最终救回率固定为最新两题已完成的1/2。应保留尝试编号，不混用不同尝试的最好结果。",
          "1343修正前后是不同模型运行，不是同一轨迹从早停点接着执行。观察支持旧规则误拦、修正后容许完整修复的机制解释，但仍需同条件重复验证。",
          "## 当前结论与下一步", "",
          "已验证的价值：减少错误中止，允许测试失败后的修正与最终提交；1343出现了正式成功。尚未证明的价值：失败反馈能稳定提供更好的定位、能在干净V1失败题上提高解决率。",
          "下一项最值得修的是失败文件AST解析失败时仍保留其当前源码线索：从可见错误提取路径/行号，直接提供当前文件的错误附近窗口并标注无法解析；不要用隐藏参考补丁，也不要把过时索引假装成当前代码。再区分语法修复、补丁逻辑问题和真正需要换位置的失败。",
          "评估先固定V1失败题（明确区分模型/补丁失败与环境失败），记录4.6是否救回；另保留V1已成功的1256检查是否回退。当前没有修改检索或停止逻辑，也没有启动新实验。"]
(out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
(out / "snapshot.json").write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({"1343_tests": len(m["tests"]), "1343_requeries": len(q),
                  "1343_changed_rankings": sum(x["candidate_order_changed"] for x in q),
                  "1343_missing_failure_file": sum(not x["focus_file_present"] for x in q),
                  "1694_current_complete": fixed[ids[1]]["current_complete"]}, ensure_ascii=False))
print(out)
