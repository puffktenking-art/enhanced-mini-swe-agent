# A7 成员 A 交接

成员 A 提供题面解析、可见测试及反馈、冻结预测的官方评分适配。改进通过 mini-SWE-agent 的 `agent_class` 接入，组内可以将 A 的接口分别接到仓库检索和修复控制器。

最新的 [V8 与 V8.1 实验记录](member-a-v8.md) 包含开发集 22/23 和 23/23 的本地官方评分、辅助诊断范围及复核方法。此前的 [V7 记录](member-a-v7.md) 说明可选检查降级与 14/23 的结果。[原始交接](member-a-a7-status.md) 保留 V0、V5 和 V6 的历史状态。

| 工作 | 入口 | 输出 |
|---|---|---|
| 4.1 任务理解 | [`analyze` 和 `plan_reproduction`](../src/minisweagent/enhanced/issue/) | 实际与预期行为、证据行号、约束、未知项和待审阅的复现计划。模型推断记录在 `inferences`。 |
| Agent 接入 | [`TaskAgent`](../src/minisweagent/enhanced/task_agent.py) | 将结构化题面和可选测试反馈加入模型请求，并在轨迹中记录。 |
| 4.4 智能测试 | [`discover`、`select`、`execute`、`compare`](../src/minisweagent/enhanced/testing/) | 在同一原始提交与候选补丁下使用同一测试计划，记录失败转通过、回归、持续失败和证据不足。 |
| 官方评分 | [`evaluate.py`](../experiments/evaluate.py) | 将冻结预测交给官方评测，汇总逐题状态、费用和修复率。 |

## 接入和回归测试

在已有的 mini 配置中合并以下设置，保留小组的模型与环境配置。

```yaml
agent:
  agent_class: minisweagent.enhanced.task_agent.TaskAgent
  structured_issue: true
  local_issue_analysis: false
  visible_test_feedback: false
```

`local_issue_analysis` 可为已配置的本地 Ollama 启用一次额外的题面分析，并计入总模型调用预算。用 `structured_issue: false` 运行原题对照。修复控制器接入测试后，启用 `visible_test_feedback`，并在下一次模型请求前调用 `agent.add_visible_test_feedback(summarize_feedback(before, after))`。测试排序消融使用 `ranked=False`，并固定候选集、预算和环境。测试接口和输入示例见[可见测试说明](../src/minisweagent/enhanced/testing/README.md)。

从仓库根目录运行以下命令。

```bash
python -m pip install -e '.[dev]'
python -m pytest -q tests/enhanced tests/agents/test_default.py
```

## 实验入口

将示例中的输入路径和镜像换成所选题目的本地输入。输出目录每次新建。

```bash
# 逐题导出公开题面、证据行号与待填写的人工复核表
python experiments/review_issues.py prepare path/to/dev.parquet runs/issue-review --count 23
python experiments/review_issues.py score runs/issue-review/review.csv

# 在两个隔离环境中比较同一候选补丁前后的可见测试
python experiments/visible_pair.py path/to/issue.md path/to/candidate.patch runs/visible-pair \
  --image "$BASE_IMAGE" --base-commit "$BASE_COMMIT" --python "$REPO_PYTHON" --max-tests 4 --seconds 90

# 评估已冻结的预测
python experiments/evaluate.py --predictions path/to/predictions.jsonl \
  --output-dir runs/official-score --runtime path/to/scoring-runtime
```

逐题审阅使用 Parquet 中的 `repo`、`instance_id`、`problem_statement` 三列。人工复核表的字段填 `1`、`0` 或留空。可见测试的运行端需要 Docker，`--python` 指向容器内的 Python。显式指定 `--python-repro-block` 可在隔离容器中执行选中的题面示例。官方评分环境使用 SWE-bench 5.0.2，并在 `--runtime` 目录下提供 `.venv/bin/swebench` 与 `.venv/bin/python`。

### 提交前的题面诊断检查

`visible_pair.py --issue-probe` 可根据题面中明确的命令、输入和输出行执行诊断检查。当前支持 Pylint 的 `--notes` / `W0511`，并使用固定的容器命令和纯注释输入。证据不足或命令无法运行时，结果标为未验证。检查会在原始提交上核对题面描述的实际输出，再逐行比较候选的诊断。候选检查器崩溃时会保留文件和异常信息。开始复现后，在总测试数里保留一个名额给这项检查。

可见测试排序优先考虑题面中的诊断名、命令选项和补丁修改的同名源码模块，优先覆盖不同测试函数。旧 Pylint 候选的三项导入名测试全通过。新的题面检查复现了原提交仅有第 1 行警告，并发现旧候选在 `pylint/checkers/misc.py:122` 抛出 `NameError`。该补丁仅用于回放。

实际跑分入口 `run_member_a_bench_corrected.py run` 用 `--member-a` 启用结构化题面与提交前的测试反馈，用 `--no-member-a` 使用原题面和跳过测试反馈。两个版本共享仓库定位、模型和预算。模型请求按单题剩余时间设定超时，每次仅发起一次请求。反馈提供候选补丁 SHA-256。首次提交后若反馈导致补丁变化，最终评分和已测试候选分别记录各自的 SHA-256。每个版本连续三题未达到官方修复标准时停止。

## 已验证的结果

- 更新规则后，23 道已知开发题中，已有实际行为的 20 题输出一致。补齐了 `pydicom-1413` 的 TypeError（第 18 行）、`pvlib-1707` 的条件性 NaN（第 3 行）和 `pydicom-901` 的重复日志（第 2 行及第 6–14 行）。23 题的预期行为和模型推断字段一致，人工复核待填。
- 在 `marshmallow-code__marshmallow-1343` 的冻结候选上，题面公开示例从报错变为正常退出，三项可见测试前后均通过。下一次模型请求能收到测试反馈的行为已用固定输出模型测试。
- 官方评测适配器在同题既有冻结候选上得到 FAIL_TO_PASS 1/1、PASS_TO_PASS 24/24。该结果用于验证评分链路。本地模型的多题修复率需要结合小组控制器再次评估。
