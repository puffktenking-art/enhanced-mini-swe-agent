# 六个模块共用的数据接口

下表是三人开发时共用的接口约定。之后可以实现为带类型标注的 Python 类；功能分支开始开发后，尽量保持字段名稳定。所有路径都指向该 issue 的隔离工作目录。

| 数据结构 | 必需字段 | 生产模块 → 使用模块 |
| --- | --- | --- |
| `TaskSpec` | `instance_id`、`repo`、`base_commit`、`problem_statement`、`constraints` | Issue 分析 → 所有模块 |
| `RepoContext` | `revision`、`hits`（路径、符号、行号、分数、片段）、`relations`、`calls`、`parse_errors` | B 仓库理解 → A 测试映射、C Patch 规划 |
| `PatchPlan` | `target_files`、`steps`、`rationale`、`risk` | Patch 规划 → Patch 生成 |
| `PatchCandidate` | `diff`、`changed_files`、`attempt` | Patch 生成 → 测试选择与修复控制 |
| `SelectedTests` | `commands`、`selection_reason`、`time_budget_seconds` | 测试选择 → 执行环境 |
| `TestResult` | `command`、`exit_code`、`stdout_path`、`duration_seconds` | 执行环境 → 错误诊断 |
| `Diagnosis` | `failure_type`、`evidence`、`likely_location`、`suggested_next_step` | 错误诊断 → 修复控制 |
| `RepairDecision` | `action`（`search`、`patch`、`test`、`diagnose`、`rollback`、`finalize`、`stop`）、`reason`、`remaining_budget`、`query_spec`、`target_snapshot` | B 修复控制 → agent 主循环及 A/C |

每次运行还须记录模型名称和版本、配置对应的提交、issue ID、工具调用数、运行时间、API 成本、最终 Patch、评测结果及所有中间尝试。隐藏评测测试和参考 Patch 不能提供给 agent。
