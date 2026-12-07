# B 模块：仓库理解与修复决策

本文对应《分工》中的 4.2 和 4.6。B 输出检索上下文与下一步决策；A 执行测试，C 生成、应用、回滚补丁并提供诊断。当前代码是可独立调用的模块，团队主循环接入仍需三人联调。

## 文件怎么找

| 位置 | 对应分工 | 负责什么 |
| --- | --- | --- |
| `src/minisweagent/enhanced/repository/retrieval.py` | B 4.2 | AST 代码索引、BM25、静态 import/调用线索、候选排序与图扩展 |
| `src/minisweagent/enhanced/repository/semantic.py` | B 4.2 | 可选 Embedding、缓存和排序融合工具 |
| `src/minisweagent/enhanced/repository/context_pack.py` | B 4.2 | 同一排名先给前三片段，需要时再补后续片段 |
| `src/minisweagent/enhanced/repository/feedback.py` | B 4.2 | 将可见失败日志转成下一轮检索线索 |
| `src/minisweagent/enhanced/repair/controller.py` | B 4.6 | 状态转换、去重、停止条件和预算 |
| `src/minisweagent/enhanced/repair/repair_session.py` | B 4.6 | 在 4.2、A 的测试结果、C 的补丁和诊断之间传递结果 |
| `src/minisweagent/enhanced/evaluate_*.py`、`embedding_pilot.py`、`visualize_*.py` | 离线实验 | 运行开发题和画图，不属于 agent 运行时 |
| `tests/enhanced/` | 验证 | B 的构造仓库测试及只供离线评分的目标标签 |

`enhanced/` 根目录保留了 `retrieval.py`、`feedback.py`、`semantic.py`、`context_pack.py`、`controller.py` 和 `repair_session.py` 兼容入口，之前的 import 与 VS Code 命令继续可用。修改逻辑时进入上表中的 `repository/` 或 `repair/`，不要在兼容入口重复写实现。《分工》列出的 `indexing/index.py` 等是拟新增文件；当前按职责先分成两个包，尚未把每个内部步骤拆成单独文件。

## 4.2 仓库理解

入口是 `minisweagent.enhanced.retrieval.retrieve(root, revision, query, top_k=8, graph=True, feedback=None, embed=None, index=None, issue_aware=True)`。`root` 必须是当前题目的隔离仓库；`revision` 是本次索引对应的版本。命令行入口还会核对 `git HEAD` 与题目 `base_commit`。切换题目后不要复用旧索引。默认会用 issue 标题与明确点名的符号辅助排序；离线评估仍可用 `issue_aware=False` 保留原方法作为对照。

团队联调请用 `retrieve_variant(..., variant=...)` 或 `RepairSession.search(variant=...)` 明确选择方案：`bm25`＝纯 BM25 片段排序；`bm25_graph`＝BM25 加 import 图；`issue_graph`＝题目线索、BM25 与图；`issue_graph_embedding`＝再加入 Embedding 排序，必须提供 `embed`。默认是 `issue_graph`。四种方案都保留，不因本地十题结果删除任何一种。**BM25 是排序方法；函数级是评分粒度**，同一函数级评分同时用于比较这些方案。旧的原版 mini-SWE-agent 是另一个系统基线，不等同于这里的纯 BM25。

流程：扫描 Python 文件，按模块、函数、类、方法切片；用 `ast` 收集定义、import 与可静态识别的调用；BM25 计算初始相关度；可选 Embedding 排序经 RRF 融合；然后补充 import 图邻居，返回 Top-K 片段、路径、行号、理由、解析错误和相关边。动态调用如果无法静态确定，标为 `unknown:`，不能把它当成确定的调用关系。当前图主要支持文件级 import 扩展；复杂继承、反射、运行时 import 不在静态解析范围内。

`RepositoryIndex.create(root, revision)` 可复用索引；仓库文件变化或切换 revision 后调用 `index.refresh(revision, changed_paths)`。当前刷新会完整重建索引以保证正确性；`index.neighbors(path, direction="both", hops=1)` 查询一至多跳的文件 import 邻居。

交给模型时使用 `context_page(context)` 取得固定 Top-8 排名的前三个完整片段；需要更多证据时用 `context_page(context, start=3, count=5)` 补充剩余片段。每段都带路径、函数名、行号和入选原因。这个分页不会重新检索或改变顺序。离线报告给出 tokenizer 估算；团队接入模型后要记录 API 返回的实际输入 tokens。

函数级离线评估使用仓库中的 `tests/enhanced/data/function-targets.json`，位置来自原始修复 PR 的生产代码改动，不能传入 agent。`evaluate_functions` 同时检查目标是否进入前 50 候选、最终前 3 / 前 8，并逐题列出参考位置。新增方法在基线版本不存在时，用已有的所属类作为可检索目标；模块级改动用 `<module>` 片段。十道开发题仅用于定位错误，正式结论需在未参与调整的新题上验证。

可见测试失败后，C 的诊断或 A 的测试日志可经 `from_test_failure(issue, test_name, output)` 转成 `SearchFeedback`，再传给 `retrieve(..., feedback=...)`。它从可见 traceback 提取路径、符号、错误类型，提升失败路径的排序。参考补丁、`labels.json` 和隐藏测试只能供离线评估，不能传入检索或模型上下文。

若启用 OpenAI Embedding，可把 `openai_embedder(model)` 包在 `cached_embedder(provider, model, cache_dir)` 中，再传给 `retrieve` 的 `embed` 参数。需要调用方配置 `OPENAI_API_KEY`、选择可用模型、把 `cache_dir` 指向 D 盘，并把这部分 Token、费用和调用计入共享预算。默认不调用 API。

## 4.6 修复决策

`RepairController(Budget(...))` 从 `decide(Event.START)` 开始；每次 A/C/B 完成一个动作后，主循环传入对应 `Event`，得到 `RepairDecision(action, reason, remaining_budget, query_spec, target_snapshot)`。`SEARCH` 调 B，`PATCH`/`ROLLBACK` 调 C，`TEST` 调 A，`DIAGNOSE` 调 C；`FINALIZE` 只表示可见测试通过，是否在官方隐藏评估中解决要另行判断。

失败后有新定位证据，发 `DIAGNOSIS_NEW_LOCATION` 并给 `query`；位置明确但需改补丁，发 `DIAGNOSIS_REVISE`。测试产生新回归时发 `REGRESSION`，并提供 C 创建的 `target_snapshot`；收到 `ROLLBACK_DONE` 后再测。`PATCH_READY` 可带 `candidate_hash`，失败事件可带 `failure_fingerprint`，用于检测重复。环境异常用 `ENVIRONMENT_ERROR`，不要记成补丁失败。

调用外部模型或测试前，主循环必须检查共享预算。调用后用 `record_usage(model_calls=..., test_runs=..., repair_attempts=..., tokens=..., cost_usd=...)` 记真实消耗。这里的费用预算是软限制：单次 API 调用的实际费用在返回后才能确定。A、C 的计费也必须写入同一预算对象；目前尚无团队统一计费适配器。

`RepairSession.create(root, revision, issue, budget)` 把 4.2 与控制器接在一起：`start()` → `search()` → C 交回补丁后 `patch_ready(diff, ...)` → A 交回 `test_result(passed, test_name, output)` → C 诊断后 `diagnosis(new_location=True, evidence=...)` → 再次 `search()`。搜索结果包含首次前三片段和下一步决策；失败检索继续保留原 Issue 线索，并加入可见测试与诊断信息。C 修改仓库后先调用 `refresh(revision, changed_paths)`。这个适配器不替 A/C 执行补丁或测试，团队主循环仍需连接它们。

## 本地验证

在项目根目录、已激活 D 盘的 `nlp` Conda 环境后运行：

```powershell
python -m pytest tests/enhanced/test_b_modules.py -q --basetemp D:\projects\nlp\tmp\pytest-b
python -m minisweagent.enhanced.evaluate_retrieval D:\projects\nlp\benchmark-dev --top-k 8
python -m minisweagent.enhanced.evaluate_functions D:\projects\nlp\benchmark-dev --labels tests/enhanced/data/function-targets.json --output-dir D:\projects\nlp\reports\function-audit
```

第二条只读取 D 盘开发题的 `task.json`、`repo` 和离线的 `labels.json`，报告 BM25 与 BM25+图扩展的 Recall@8 / MRR@8。它不运行 agent、不开 Docker，也不能代替最终 SWE-bench 解决率和 SWE-agent 对比。正式评估须由团队在一致模型、题目、预算和容器环境下完成。
