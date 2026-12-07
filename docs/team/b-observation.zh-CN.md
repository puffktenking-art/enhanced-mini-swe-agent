# B 模块：从一题观察到十题比较

所有命令在 VS Code 的 PowerShell 终端运行。打开 `D:\projects\nlp\mini-swe-agent`，用“Python: Select Interpreter”选择 `D:\projects\nlp\conda\envs\nlp\python.exe`。以下输出均写到 D 盘。不要把 `benchmark-dev/*/labels.json` 或离线报告交给 agent；它们只供人工评估。

## 1. 先确认环境和模块测试

```powershell
. 'D:\projects\nlp\activate-nlp.ps1'
python -c "import sys; print(sys.executable)"
python -m pytest tests/enhanced/test_b_modules.py -q --basetemp D:\projects\nlp\tmp\pytest-b
```

第二行应打印 D 盘 `nlp` 的 Python；测试应显示 `7 passed`。测试覆盖 AST import/别名/未知调用、索引刷新、Embedding 缓存、失败反馈、控制器状态转换、重复失败和回滚。这是“程序按设计运行”，还不是“真实 issue 修复成功”。

## 2. 观察一题的输入、检索输出

先打开 `D:\projects\nlp\benchmark-dev\pydicom__pydicom-1694\task.json`：`problem_statement` 是用户报错，`base_commit` 是必须恢复的仓库版本。`repo\` 是该版本的实际代码。只在评估时打开 `labels.json`；它标出参考修改文件，不是 agent 的输入。

```powershell
python -m minisweagent.enhanced.retrieval D:\projects\nlp\benchmark-dev\pydicom__pydicom-1694\task.json D:\projects\nlp\benchmark-dev\pydicom__pydicom-1694\repo --top-k 8 --output D:\projects\nlp\reports\pydicom-1694-retrieval.json
```

在输出中看 `revision` 是否是题目的 `base_commit`；看 `hits` 里的 `path`、`symbol`、`start_line`、`reason`、`snippet`，再看 `relations` 和 `calls`。本题参考修改文件是 `pydicom/dataset.py`，该文件在当前 BM25 与图扩展结果中都是第 2 名。`reason=import graph` 表示图关系补入的片段。

## 3. 画 AST 解析出的关系图

```powershell
python -m minisweagent.enhanced.visualize_graph D:\projects\nlp\benchmark-dev\pydicom__pydicom-1694 --focus pydicom/dataset.py --hops 1 --direction out --output D:\projects\nlp\reports\pydicom-1694-graph.md
```

用 VS Code 打开 `.md`，按 `Ctrl+Shift+V` 看 Markdown 预览。图中 `A → B` 表示 A 的代码 import B。焦点文件高亮；图下面列出 AST 识别的函数/类及行号、部分静态调用。`--direction in` 看谁 import 此文件，`both` 看双向；`--hops 2` 看两跳，但图会明显变密。若预览器没有渲染 Mermaid，Markdown 中的 `flowchart` 源码和下方表格仍可读。

AST 是**单个 Python 文件的语法树**，例如一个函数定义节点下面有参数、调用、返回值。这里的仓库图是**使用 AST 提取 import 与调用后组合成的跨文件关系图**。静态图不能准确表示反射或动态 import，`unknown:` 是未能确定的调用目标。

## 4. 看十题的逐题变化

```powershell
python -m minisweagent.enhanced.evaluate_retrieval D:\projects\nlp\benchmark-dev --top-k 8 --details-output D:\projects\nlp\reports\b-retrieval-10-issues.json --report-output D:\projects\nlp\reports\b-retrieval-report.md
```

打开 Markdown 报告，先看总表，再看每题的三份 Top-8 列表。重点观察：`pylint-dev__astroid-1196` 是原图扩展新增命中的题；`pydicom__pydicom-1139` 和 `pylint-dev__astroid-1978` 在原来的 BM25 与 BM25+图下都未命中。记录这些题为什么成功/失败，再改算法。原来 10 题的 BM25 Recall@8 是 0.70，加入图后是 0.80；MRR@8 分别约为 0.375 和 0.389。这是开发集上的文件定位效果，不是修题成功率。

现在报告还包含第三组“题目线索 + 图”：它额外重视 issue 标题、明确点名的方法和文件，默认由 4.2 使用。开发题中 Top-3 文件命中由 BM25+图的 5/10 增至 7/10，但部分题排名下降。此规则只读取 issue 原文，不读取 `labels.json`。每次调整后检查逐题退步，并在新题上验证。只提高排名不会自动减少 Token；集成主循环时需先提供前三片段，证据不足时才逐步展开。

若要每道题都有自己的可视化视图，运行：

```cmd
set "MSWEA_GLOBAL_CONFIG_DIR=D:\projects\nlp\config\mini-swe-agent"
python -m minisweagent.enhanced.visualize_issues D:\projects\nlp\benchmark-dev --output-dir D:\projects\nlp\reports\issue-views --top-k 8
```

打开 `D:\projects\nlp\reports\issue-views\index.md`，按 `Ctrl+Shift+V` 预览，再点任意 issue。每页依次展示：题目原文标题、Top-K 候选文件及 import 图、片段排名表、题目与片段的文本重合词、AST 提取的文件—类—方法结构。蓝色节点来自 BM25，绿色节点至少有一个片段是图扩展补入的。图中展示的是检索证据，不能把它当作模型已经判断出根因。当前 `pydicom-1694` 虽命中 `dataset.py`，却没有把真正的 `Dataset.to_json_dict` 方法作为候选片段；这正是后续改进函数级定位的一个例子。

## 5. 改一处、观察一次

先选择一个清楚的问题：例如两道未命中题中的其中一道。追踪 `retrieval.py` 的 `bm25_scores()` 和 `retrieve()`，看关键词、初始排名、图邻居、最终 `hits`。若是报错定位问题，追踪 `feedback.py` 的 `from_test_failure()`；若是修复步骤问题，追踪 `controller.py` 的 `decide()`。每次只改一种机制，重跑第 1 与第 4 步，保存改动前后逐题结果。开发集提高后，再用从未调参的新 issue 验证；不能仅凭这 10 题宣称泛化。

## 6. 集成之后才测修题成功率

A 的测试、C 的补丁与诊断接入主循环后，让原版 mini、完整系统和两个 B 消融版本从相同 `base_commit` 出发，使用同一模型、题目、预算和正式评测器。记录每题 patch、是否通过隔离评测、工具调用、Token、运行时间和费用。B 的独立检索报告不能替代这个实验。
