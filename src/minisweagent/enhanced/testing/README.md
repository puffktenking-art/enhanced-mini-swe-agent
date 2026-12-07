# 智能测试接口

只发现、选择和运行当前环境中可见的测试，不访问参考补丁或隐藏测试。所有返回值可用 `json.dump` 保存。`env` 使用 mini 的 `execute({"command": ...}, timeout=秒数)` 接口，支持本地或容器环境。

```python
from minisweagent.enhanced.testing import discover, select, execute, compare

visible = discover(env, python="python", runner="auto")
plan = select(
    issue,
    graph,
    patch,
    history={},
    budget={
        "candidates": visible,
        "python": "python",
        "max_tests": 10,
        "max_seconds": 60,
        "timeout_per_test": 20,
        "evidence_dir": "artifacts/testing",
        "ranked": True,
        "stop_after_failed_tier": False,  # 前后成对比较时继续执行所有已选测试
    },
)
before = execute(plan, env, revision="base")
# 调用者此时应用候选补丁，再使用同一个 plan。
after = execute(plan, env, revision="candidate")
comparison = compare(before, after)
```

`revision` 是证据标签，函数不会切换代码版本。`python` 是目标环境中的解释器路径，不是默认使用宿主机的解释器。`evidence_dir` 是调用者所在机器的日志目录；每次执行生成独立目录，保存 `plan.json`、`results.json` 和逐测试完整输出日志。

- `issue`：字典或 Pydantic 对象，含 `raw_issue`、`keywords`、`paths`、`symbols`。
- `graph`：`{"nodes": [{"id": "...", "path": "...", "symbol": "..."}], "edges": [{"source": "...", "target": "..."}]}`，也支持数据类及 `to_dict()` 对象。
- `patch`：统一 diff 字符串，或 `{"paths": [...], "symbols": [...]}`。新旧路径、hunk 中函数和类名称用于定位。
- `history`：以完整测试 ID 为键，记录 `{"failed": true, "duration": 2.5}` 或 `status`。未提供耗时的候选默认估计 1 秒。
- `candidates`：必须提供 `discover` 报告或测试候选列表。每项至少包含 `id`；可含 `path`、`symbol`、`runner`（pytest/unittest）、`estimated_seconds`。pytest 使用完整 `文件::类::方法[参数]`；unittest 使用完整点分测试 ID。同名方法不合并。

评分为 `0.45 D + 0.25 R + 0.2 H - 0.1 cost`。D 是修改路径/符号的直接命中（1）或共享调用图无向最短距离 `1/(1+距离)`；同时提供修改路径与符号时必须同时匹配，避免跨文件同名函数互相污染。测试节点先匹配完整 ID，其次匹配路径和符号的组合。R 是测试名称和路径与问题词的重合比例；H 表示历史失败（0/1）；cost 为预计耗时除以总时间预算，最多为 1。完整分项保存在计划中。默认先为 direct、related、regression 各保留一个位置，再按分数填满剩余预算；可通过 `tier_quotas` 修改。

默认执行顺序是 direct → related → regression。`stop_after_failed_tier=True` 时，前一层必须全部通过才进入后续层；否则后续项记录为 `blocked_by_failed_tier`，不会执行。基线和候选需要保持同组配对证据时，按上例显式设置为 `False`。`ranked=False` 关闭排序、分层保留与阶段门禁，严格按发现顺序选择和执行，供消融使用。

`max_tests` 是最多选择的测试数，可以为 0；`max_seconds` 同时限制选择时的预计总耗时和执行时的实际墙钟时间；`timeout_per_test` 限制单项执行。解释器启动和测试框架开销计入实际时间。超时可能有少量清理开销。收集阶段另有 `discover(timeout=60)`，不计入执行预算。

收集失败时保留错误与原输出，并以可见测试文件作为保底候选（`status="fallback"`）。保底文件必须实际执行且收到结构化测试报告，才能记为通过；实际子测试 ID 保存在 `observed_tests` 中。这种结果是文件粒度，不能据此推断未执行的测试。

`compare` 返回失败变通过、通过保持通过、通过变失败、失败保持失败，以及无法判断、前侧缺失、后侧缺失的测试列表与数量。超时、异常退出、无结果、预算耗尽、跳过、预期失败、收集错误均不会算作通过。`all_observed_pass` 仅描述两次都有有效证据的选中测试，不代表官方完整测试集或 SWE-bench 成绩。

`summarize_feedback(before, after, issue_reproduction=None, reported_error=None)` 将同一测试计划的前后结果转成模型可读的 JSON。摘要包含候选版本、题面复现状态、全部可见测试变化计数和最多三条明细。回归和持续失败排在前面，超时与缺失保留原状态。诊断从此次运行的结构化记录取短文本；完整输出仍在原日志中。`issue_reproduction` 可直接使用 `visible_pair.py` 的 `comparison.json` 同名字段。
