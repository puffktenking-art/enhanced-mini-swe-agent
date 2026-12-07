# 分工 C 实验与交付

分工 C 完成了 4.3 补丁生成与版本管理、4.5 结构化诊断，以及两者与测试、检索和控制模块的交接接口。8 个构造开发任务上，三种配置每题各有一次修复机会，均为 0/8。对完整 C 被拒的候选，每题再给一次只改写当前函数的机会，8 个新候选全部可应用，4 个通过了全部可见及留出测试。后一组每题多用一次模型调用。

[离线实验看板](../../dashboard/patch-diagnosis.html)　[接入与复现说明](patch-diagnosis.md)　[海报插图](patch-outcomes.png)

Windows 上，分工 C 的 43 项验收测试全部通过。Linux 容器中，43 项 C 测试与 75 项原版代理、包入口及序列化回归测试合计 118 项，全部通过。诊断验收含 19 条标注日志，版本验收覆盖新增、删除、冲突、非法路径、语法错误、并发提交与往返恢复。开发推理使用 Python 3.12.16，官方评分使用 Linux、Python 3.10.12 和 SWE-bench 4.1.0。[机器可读结果](../../experiments/patch_diagnosis/results.json)

## 同预算比较

三个配置使用同一份初始代码、同一份有缺陷的 P1 和同一批可见测试。每题有 3 个可见样例、3 个留出样例。模型为本机 Ollama 的 llama3:8b，温度为 0，种子为 7，每次最多输出 384 Token。每题轮换三组的运行顺序。模型生成结束后，评分程序才读取留出样例。

| 配置 | 新候选可应用 | 可见全过 | 可见及留出全过 | 重提 P1 | 反馈首位命中目标符号 | 输入 / 输出 Token |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 完整 C | 0/8 | 0/8 | 0/8 | 6/8 | 8/8 | 6,340 / 803 |
| 关闭补丁规划 | 1/8 | 0/8 | 0/8 | 7/8 | 8/8 | 6,028 / 495 |
| 使用原始日志 | 1/8 | 0/8 | 0/8 | 7/8 | 1/8 | 4,831 / 990 |

“重提 P1”按模型的实际回复复核。把回复中的编辑应用到最初源码，如果产生的文本与已有 P1 完全相同，就计为一次重提。完整 C 有 6 次这样的重提，另外 2 次缺少符合约定的修复计划。两种消融各有 1 个可应用的新补丁，均未通过全部可见测试。每条错误、原始回复和相对初始版本的预测均已留存。[逐题重放核查](../../../a7-runs/c-development-frozen/proposal-audit.json)

符号命中衡量交给下游的首个源码符号是否等于任务设定的目标。结构化组使用堆栈、变更行与代码片段的交集，原始日志组取实际打印出的最内层任务源码帧。每题的检索上下文只有目标函数和一个相邻函数。这个指标能说明 C 是否把故障指向了预期函数，无法证明它推断出了具体的逻辑错误。

最终工作树包含候选被拒后保留的 P1。相对最初基线，完整 C 的 8 个原失败样例全部转为通过，但原先通过的 16 个样例中有 8 个失败。关闭规划与使用原始日志的两组均为 7/8 转为通过、7/16 出现回归。逐项结果解释了为什么修好原来的失败样例，整题仍可能没有解决。24 次本地推理的直接 API 费用为零。运行时间、测试耗时、调用数和 Token 分位数见汇总。[冻结清单](../../../a7-runs/c-development-frozen/manifest.json)　[指标与分母](../../../a7-runs/c-development-frozen/summary.json)

## 候选被拒后的补救

在 `empty-list` 上，模型要求把旧文本 `None` 替换为 `[]`，但 P1 的当前函数里已经没有 `None`。放宽匹配会让补丁落到未经确认的位置。补救入口先核对 B 提供的 revision、文件、函数和行区间，再让模型根据失败证据重写这一段。宿主端检查声明和参数，生成增量 diff，并沿用原有校验与快照流程。

触发条件预先固定为完整 C 中出现生成格式或校验错误的全部任务。8 题均符合，均获得一次额外调用。结果为 8/8 可应用、4/8 全部通过。修好的任务是 `empty-list`、`clamp-upper`、`stable-unique`、`tail-count`。额外调用共使用 2,798 个输入 Token 和 766 个输出 Token。`last-suffix` 的 3 个留出样例全过，但可见样例只过了 1 个，仍计为失败。要区分额外预算和改写方式各自的作用，还需要同样拥有第二次调用的对照组。[补救实验逐题结果](../../../a7-runs/c-recovery-frozen/summary.json)

## SQLFluff 真实开发题

在 SWE-bench Lite dev 的 `sqlfluff__sqlfluff-1625` 上，三组使用项目已有的模型初稿和 Issue 中的两个 T-SQL 查询。完整 C 与原始日志组都用尽 384 个输出 Token，返回的 JSON 字符串不完整。关闭规划的回复未能在当前文件中唯一匹配旧文本。三个配置最后导出了同一份初稿。公开复现中，无别名查询通过，带别名的查询仍触发 L031。

三个预测分别由官方 harness 在独立容器中评分。三份补丁都能应用，三组均为 **0/1 resolved**。每组的 FAIL_TO_PASS 为 **0/1**，PASS_TO_PASS 为 **63/64**。这道题检验了真实仓库的接入、失败后的导出和独立评分流程。它只覆盖一个开发实例。[逐组官方报告](../../../a7-runs/c-sqlfluff-frozen/official/summary.json)

## 展示与团队交接

演示时打开看板的“回滚演示”。先展开 P1，指出空列表已通过，而同一条 `None` 测试由基线 PASS 变成 FAIL。再展开 P2 和“恢复 P1”，可以看到旧失败随旧快照一起回来。最后打开“恢复 P2”，三条测试再次全过。这里使用固定模型回复，测试与版本切换实际执行。[演示轨迹](../../../a7-runs/c-rollback-frozen/demo.json)

英文海报可使用以下结果表述。

> On eight constructed tasks, none of the three one-call configurations passed every visible and held-out check. The full configuration identified the target symbol in all eight cases, but six model responses repeated the previous patch. A separate retry with one additional call and a verified function span solved four of the eight tasks. All three one-call configurations failed on the SQLFluff development instance.

团队报告可据实列出 C 的贡献为补丁规划与校验、私有 Git 快照、回滚与导出、带证据的诊断、失败候选补救及对应实验。Codex 辅助编写和验证这些代码并整理实验材料。实验候选由本地 llama3:8b 生成，回滚演示使用固定回复，官方结果来自独立 SWE-bench harness。

本地功能分支为 `feature/patch-diagnosis`。同预算实验冻结提交为 `e0f1376`，补救实验冻结提交为 `2835355`。工作区另保留 `c-development-01` 和 `c-sqlfluff-01` 两次前期调试记录。上述数据均来自带 `frozen` 的目录。团队仓库与 A/B 集成分支在本次开发时不可读取，正式任务集和统一预算亦未取得。六模块正式消融、团队分支合并和成员交叉审查仍待联调。
