# B-Trace-Adaptive-V2 实验说明

在 `bench/scripts/b_trial.py` 中选择 `B-Trace-Adaptive-V2` 即可启用。原有 `B-Trace-Adaptive` 仍调用原来的类。两个版本共享代码定位、公开测试候选和工具接口。V2 不使用题号、仓库名、参考补丁、隐藏测试或专用替换规则来决定如何修复。

## 工作方式

1. 引导模型从问题描述中提炼可执行断言，检查预期行为与相邻输入。模型可以在编辑前写入 `/tmp/issue_check.py`。没有脚本时继续常规修复。
2. 在断网容器内检查脚本大小与语法，要求含有 assert。只有原始版本出现可识别的失败，后续才会用同一脚本摘要检查候选。超时、缺依赖、脚本被替换等情况记为未知。每题最多五次自动检查。每次执行脚本的超时为 10 秒。
3. 用跟踪文件的 diff 摘要划分编辑阶段。没有改动时，命令、输出和返回码完全相同的重复轮次可从后续请求中成对省略。首次观察和本地完整轨迹保留。模型仍可执行命令，重复调用仍计入费用。
4. 没有改动时，第 10 次调用或更早发现重复操作会提醒先做小改动。已有改动时，依据剩余调用、编辑后间隔和重复信号提示验证，尽早为生成、检查、提交补丁留出时间。
5. 只在预算到限且没有主动提交时考虑快照。候选需通过文件范围、语法和 diff 摘要核对。排除已观察到自测失败或公开测试失败的候选，依次按自测通过、公开测试通过、修改时间排序。明确撤销至空 diff 时不恢复。

## 运行和计分

另有独立的实验选项 `B-Trace-Adaptive-V2-Reset`。连续四次单命令操作的命令、原始输出、返回码和跟踪文件摘要完全相同时，只重置一次后续请求的对话上下文。保留系统提示、原题、初始定位和最近输出摘要，工作区、候选、模型调用次数、计费和原始审计轨迹均保留。可在 `info.reset_at` 查看触发步数，0 表示没有触发。此选项只在三道触发重复的题上做过续跑，尚未独立重跑完整 Dev23。

在仓库根目录使用项目 Python 环境。Windows 本地测试还需将 `MSWEA_BASH_PATH` 指向 Git Bash 的 bash.exe。

```bash
python -m pytest -q tests/enhanced/test_trace_v2.py tests/enhanced/test_trace_reset.py tests/enhanced/test_adaptive_trace.py
```

已有开发集快照、分词缓存与指定 Docker 镜像时，可以用确定性模型检查连通性。以下命令不发起在线模型请求。

```bash
PYTHONPATH=src python bench/scripts/b_trial.py "$HOME_DIR" "$INSTANCE_ID" B-Trace-Adaptive-V2 v2-smoke --split dev
```

`HOME_DIR` 需包含 `bench/dev/tasks.json` 和 `bench/dev/archives`。设置 `TIKTOKEN_CACHE_DIR` 指向已有的 o200k_base 缓存。在线实验沿用项目的模型适配器和预算设置，通过 `agent_for` 创建实例，每个任务使用新实例和独立隔离容器。

读轨迹时检查 `info.exit_status` 和 `info.trace_v2`。主动提交应满足退出状态为 `Submitted` 且补丁非空。到限恢复保留原退出状态，`trace_v2.fallback` 写入候选摘要。两个口径分别计分，不能把恢复补丁算成模型主动提交。最终是否解决以独立评分器为准。

## 适用范围

自写断言可能不完整。检测到 assert 并不能保证每个分支都执行了断言，普通 pytest 输出也仅作辅助信号。脚本与模型共享同一个任务容器，临时文件和依赖状态可能影响结果。快照目前面向至多 12 个跟踪的 Python 文件，不收录未跟踪文件、删除、测试或超过 200 KB 的 diff。正常主动提交不受快照过滤影响。
