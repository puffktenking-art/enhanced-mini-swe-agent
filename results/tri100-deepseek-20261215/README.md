# SWE-bench Lite 同题对照日志

2026 年 12 月 15 日 · 100 道测试题 · 3 个 Agent · 每组每题运行 1 次

[逐题索引](#cases) · [300 条运行记录](runs.csv) · [100 题横向对比](report/pairs.csv) · [实验分析](report/comparison.md) · [汇总 JSON](report/comparison.json) · [交互表格](report/results.html)

**先看一题**　从下表点击某个系统的判定，进入这次运行的日志目录。先读 `verdict.json` 和 `summary.json`，再看事件日志、`final.diff` 和评分报告。想批量分析时，下载 `runs.csv`，按 `instance_id` 对齐三组。交互表格需要下载后在浏览器中打开。

| 系统 | 最终解决 | 主动提交且解决 | 到限或异常退出后保留的补丁解决 | 非空补丁 | 平均请求数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| mini-SWE-agent | 59/100 | 46 | 13 | 91 | 67.88 |
| SWE-agent | 61/100 | 33 | 28 | 91 | 78.18 |
| A7 P2.2-A | 50/100 | 50 | 0 | 99 | 37.02 |

三组使用同一批 SWE-bench Lite 测试题、DeepSeek 官方 `deepseek-flash`，关闭思考模式。每组每题最多 100 次请求，重试计入次数，费用上限 0.30 美元，生成时限配置为 600 秒，单次输出最多 1,536 个 token。A7 另外限制 12 次检查执行。本轮 A7 基于 `e11d655`。第 60 题遇到网络中断，分析报告另列三组一起去掉该题后的结果。三套系统都能运行测试，本轮无法单独衡量测试反馈的因果效果。

## 日志怎么读

本目录收录 32,524 条运行事件和 7,866 条 SWE-agent 步骤记录。三组共请求 18,308 次，其中 18,302 次收到回复。`.jsonl` 每行是一个 JSON 对象。`runs.csv` 的文件路径从本目录起算。

| 文件 | 用途 |
| --- | --- |
| `summary.json`、`usage.json` | 查看退出原因、请求用量、耗时和费用估算。`usage.json` 与事件日志中的 `usage` 对应，统计时只算一次。 |
| `verdict.json`、`report.json` | 前者记录每次运行的独立评分结论。281 个非空补丁另附 SWE-bench 4.1.0 逐测试报告。19 个空补丁保留空文件，并标为 `empty`。 |
| `final.diff` | 最终送评的补丁。`runs.csv` 的 `patch_sha256` 可核验文件内容。三组共 300 份，均与原始封存记录逐字节一致。 |
| `mini/records.jsonl`、`mini/direct.diff` | mini 原日志记录了命令摘要哈希、字符数、返回码、输出大小、耗时等信息，未保存命令和终端输出全文。`direct.diff` 是主动提交的内容，可能为空。 |
| `swe/events.jsonl`、`swe/trajectory.jsonl` | 前者记录请求和异常。后者按原顺序保留每一步的操作、观察、公开回复、耗时和状态，去掉重复对话上下文和重复字段。步骤行数可能包含初始化与退出事件。 |
| `a7/events.jsonl`、`a7/v*.diff` | 查看定位、工具参数与输出、检查、拒绝原因、复查和补丁选择事件。`v*.diff` 是运行中保存的候选快照。自查标签只反映内部判断，最终是否解决以 `verdict.json` 中的 `ok` 为准。 |

`resolved` 表示最终判定，`explicit` 表示主动提交非空补丁。`target_failed` 是未修复的目标测试数，`regressions` 是原先通过、补丁后失败的回归测试数。空补丁没有这两项测试数值。`estimated_cny` 使用分时价格估算，`peak_cny` 使用统一高峰价。三套系统对工具操作的计数单位有差别。

## 范围和校验

- [实验参数与题目顺序](protocol.json) · [原始生成记录摘要](generated.json) · [评分汇总](verified.json) · [发布文件校验值](SHA256SUMS.txt)
- 为便于复盘，事件和步骤中的邮箱、用户路径、疑似凭证及私有地址等文本已作遮盖。补丁保留公开仓库原有的署名上下文。原始记录摘要指向本地封存版本，发布文件以本目录的 `SHA256SUMS.txt` 为准。
- 未包含 API 配置、凭证、完整镜像或仓库、重复请求上下文、答案补丁、评分脚本、评测用测试补丁或原始评测控制台转储。运行记录和补丁属于实验数据，阅读时请勿直接执行其中的命令。
- 这些测试题已用于评测。建议仅做事后分析，调参使用开发集，最终泛化能力另用未接触的样本验证。

<a id="cases"></a>
## 逐题索引

点击判定可打开对应目录。`目标` 指仍有目标测试失败，`回归` 指原有通过的用例出现失败，`两者` 指同时出现两类错误。`空` 表示没有生成非空补丁。

| 序号 | 题目 | mini | SWE-agent | A7 | A7 自查 |
| ---: | --- | --- | --- | --- | --- |
| 1 | [pylint-dev__pylint-7228](cases/pylint-dev__pylint-7228/) | [目标](cases/pylint-dev__pylint-7228/mini/) | [目标](cases/pylint-dev__pylint-7228/swe/) | [目标](cases/pylint-dev__pylint-7228/a7/) | FAILED |
| 2 | [django__django-14672](cases/django__django-14672/) | [解决](cases/django__django-14672/mini/) | [解决](cases/django__django-14672/swe/) | [解决](cases/django__django-14672/a7/) | FAILED |
| 3 | [scikit-learn__scikit-learn-15535](cases/scikit-learn__scikit-learn-15535/) | [解决](cases/scikit-learn__scikit-learn-15535/mini/) | [解决](cases/scikit-learn__scikit-learn-15535/swe/) | [解决](cases/scikit-learn__scikit-learn-15535/a7/) | FAILED |
| 4 | [django__django-11848](cases/django__django-11848/) | [解决](cases/django__django-11848/mini/) | [解决](cases/django__django-11848/swe/) | [解决](cases/django__django-11848/a7/) | FAILED |
| 5 | [django__django-12497](cases/django__django-12497/) | [解决](cases/django__django-12497/mini/) | [解决](cases/django__django-12497/swe/) | [解决](cases/django__django-12497/a7/) | FAILED |
| 6 | [sympy__sympy-19487](cases/sympy__sympy-19487/) | [目标](cases/sympy__sympy-19487/mini/) | [目标](cases/sympy__sympy-19487/swe/) | [目标](cases/sympy__sympy-19487/a7/) | FAILED |
| 7 | [django__django-13158](cases/django__django-13158/) | [解决](cases/django__django-13158/mini/) | [解决](cases/django__django-13158/swe/) | [解决](cases/django__django-13158/a7/) | FAILED |
| 8 | [scikit-learn__scikit-learn-11040](cases/scikit-learn__scikit-learn-11040/) | [目标](cases/scikit-learn__scikit-learn-11040/mini/) | [目标](cases/scikit-learn__scikit-learn-11040/swe/) | [目标](cases/scikit-learn__scikit-learn-11040/a7/) | VERIFIED |
| 9 | [sympy__sympy-24213](cases/sympy__sympy-24213/) | [解决](cases/sympy__sympy-24213/mini/) | [解决](cases/sympy__sympy-24213/swe/) | [解决](cases/sympy__sympy-24213/a7/) | FAILED |
| 10 | [django__django-12113](cases/django__django-12113/) | [解决](cases/django__django-12113/mini/) | [解决](cases/django__django-12113/swe/) | [目标](cases/django__django-12113/a7/) | UNKNOWN |
| 11 | [sympy__sympy-16988](cases/sympy__sympy-16988/) | [解决](cases/sympy__sympy-16988/mini/) | [解决](cases/sympy__sympy-16988/swe/) | [解决](cases/sympy__sympy-16988/a7/) | FAILED |
| 12 | [django__django-16379](cases/django__django-16379/) | [解决](cases/django__django-16379/mini/) | [解决](cases/django__django-16379/swe/) | [解决](cases/django__django-16379/a7/) | VERIFIED |
| 13 | [django__django-11620](cases/django__django-11620/) | [解决](cases/django__django-11620/mini/) | [解决](cases/django__django-11620/swe/) | [解决](cases/django__django-11620/a7/) | FAILED |
| 14 | [django__django-12915](cases/django__django-12915/) | [解决](cases/django__django-12915/mini/) | [解决](cases/django__django-12915/swe/) | [解决](cases/django__django-12915/a7/) | FAILED |
| 15 | [sphinx-doc__sphinx-8801](cases/sphinx-doc__sphinx-8801/) | [解决](cases/sphinx-doc__sphinx-8801/mini/) | [回归](cases/sphinx-doc__sphinx-8801/swe/) | [解决](cases/sphinx-doc__sphinx-8801/a7/) | VERIFIED |
| 16 | [sphinx-doc__sphinx-8282](cases/sphinx-doc__sphinx-8282/) | [目标](cases/sphinx-doc__sphinx-8282/mini/) | [解决](cases/sphinx-doc__sphinx-8282/swe/) | [目标](cases/sphinx-doc__sphinx-8282/a7/) | VERIFIED |
| 17 | [django__django-12453](cases/django__django-12453/) | [解决](cases/django__django-12453/mini/) | [解决](cases/django__django-12453/swe/) | [解决](cases/django__django-12453/a7/) | VERIFIED |
| 18 | [matplotlib__matplotlib-23299](cases/matplotlib__matplotlib-23299/) | [目标](cases/matplotlib__matplotlib-23299/mini/) | [目标](cases/matplotlib__matplotlib-23299/swe/) | [目标](cases/matplotlib__matplotlib-23299/a7/) | FAILED |
| 19 | [django__django-13028](cases/django__django-13028/) | [解决](cases/django__django-13028/mini/) | [解决](cases/django__django-13028/swe/) | [解决](cases/django__django-13028/a7/) | FAILED |
| 20 | [sympy__sympy-21055](cases/sympy__sympy-21055/) | [解决](cases/sympy__sympy-21055/mini/) | [解决](cases/sympy__sympy-21055/swe/) | [解决](cases/sympy__sympy-21055/a7/) | VERIFIED |
| 21 | [sphinx-doc__sphinx-8506](cases/sphinx-doc__sphinx-8506/) | [目标](cases/sphinx-doc__sphinx-8506/mini/) | [解决](cases/sphinx-doc__sphinx-8506/swe/) | [两者](cases/sphinx-doc__sphinx-8506/a7/) | UNKNOWN |
| 22 | [django__django-12125](cases/django__django-12125/) | [解决](cases/django__django-12125/mini/) | [解决](cases/django__django-12125/swe/) | [目标](cases/django__django-12125/a7/) | FAILED |
| 23 | [sympy__sympy-22005](cases/sympy__sympy-22005/) | [解决](cases/sympy__sympy-22005/mini/) | [解决](cases/sympy__sympy-22005/swe/) | [目标](cases/sympy__sympy-22005/a7/) | FAILED |
| 24 | [django__django-13768](cases/django__django-13768/) | [解决](cases/django__django-13768/mini/) | [目标](cases/django__django-13768/swe/) | [解决](cases/django__django-13768/a7/) | VERIFIED |
| 25 | [matplotlib__matplotlib-23563](cases/matplotlib__matplotlib-23563/) | [目标](cases/matplotlib__matplotlib-23563/mini/) | [空](cases/matplotlib__matplotlib-23563/swe/) | [目标](cases/matplotlib__matplotlib-23563/a7/) | VERIFIED |
| 26 | [django__django-12470](cases/django__django-12470/) | [解决](cases/django__django-12470/mini/) | [解决](cases/django__django-12470/swe/) | [两者](cases/django__django-12470/a7/) | FAILED |
| 27 | [sphinx-doc__sphinx-8721](cases/sphinx-doc__sphinx-8721/) | [解决](cases/sphinx-doc__sphinx-8721/mini/) | [解决](cases/sphinx-doc__sphinx-8721/swe/) | [解决](cases/sphinx-doc__sphinx-8721/a7/) | VERIFIED |
| 28 | [django__django-11964](cases/django__django-11964/) | [解决](cases/django__django-11964/mini/) | [解决](cases/django__django-11964/swe/) | [目标](cases/django__django-11964/a7/) | VERIFIED |
| 29 | [matplotlib__matplotlib-23562](cases/matplotlib__matplotlib-23562/) | [解决](cases/matplotlib__matplotlib-23562/mini/) | [解决](cases/matplotlib__matplotlib-23562/swe/) | [解决](cases/matplotlib__matplotlib-23562/a7/) | FAILED |
| 30 | [django__django-11905](cases/django__django-11905/) | [目标](cases/django__django-11905/mini/) | [两者](cases/django__django-11905/swe/) | [目标](cases/django__django-11905/a7/) | FAILED |
| 31 | [django__django-14752](cases/django__django-14752/) | [解决](cases/django__django-14752/mini/) | [解决](cases/django__django-14752/swe/) | [解决](cases/django__django-14752/a7/) | FAILED |
| 32 | [pylint-dev__pylint-5859](cases/pylint-dev__pylint-5859/) | [解决](cases/pylint-dev__pylint-5859/mini/) | [解决](cases/pylint-dev__pylint-5859/swe/) | [解决](cases/pylint-dev__pylint-5859/a7/) | UNKNOWN |
| 33 | [sympy__sympy-13146](cases/sympy__sympy-13146/) | [空](cases/sympy__sympy-13146/mini/) | [空](cases/sympy__sympy-13146/swe/) | [目标](cases/sympy__sympy-13146/a7/) | UNKNOWN |
| 34 | [django__django-14999](cases/django__django-14999/) | [解决](cases/django__django-14999/mini/) | [解决](cases/django__django-14999/swe/) | [解决](cases/django__django-14999/a7/) | FAILED |
| 35 | [django__django-14238](cases/django__django-14238/) | [解决](cases/django__django-14238/mini/) | [解决](cases/django__django-14238/swe/) | [解决](cases/django__django-14238/a7/) | VERIFIED |
| 36 | [pytest-dev__pytest-5227](cases/pytest-dev__pytest-5227/) | [解决](cases/pytest-dev__pytest-5227/mini/) | [解决](cases/pytest-dev__pytest-5227/swe/) | [解决](cases/pytest-dev__pytest-5227/a7/) | VERIFIED |
| 37 | [django__django-15996](cases/django__django-15996/) | [目标](cases/django__django-15996/mini/) | [目标](cases/django__django-15996/swe/) | [目标](cases/django__django-15996/a7/) | FAILED |
| 38 | [django__django-13710](cases/django__django-13710/) | [解决](cases/django__django-13710/mini/) | [解决](cases/django__django-13710/swe/) | [解决](cases/django__django-13710/a7/) | VERIFIED |
| 39 | [django__django-16229](cases/django__django-16229/) | [空](cases/django__django-16229/mini/) | [空](cases/django__django-16229/swe/) | [目标](cases/django__django-16229/a7/) | UNKNOWN |
| 40 | [scikit-learn__scikit-learn-25747](cases/scikit-learn__scikit-learn-25747/) | [目标](cases/scikit-learn__scikit-learn-25747/mini/) | [目标](cases/scikit-learn__scikit-learn-25747/swe/) | [目标](cases/scikit-learn__scikit-learn-25747/a7/) | FAILED |
| 41 | [django__django-13590](cases/django__django-13590/) | [解决](cases/django__django-13590/mini/) | [解决](cases/django__django-13590/swe/) | [解决](cases/django__django-13590/a7/) | FAILED |
| 42 | [django__django-12589](cases/django__django-12589/) | [解决](cases/django__django-12589/mini/) | [空](cases/django__django-12589/swe/) | [回归](cases/django__django-12589/a7/) | UNKNOWN |
| 43 | [django__django-12308](cases/django__django-12308/) | [解决](cases/django__django-12308/mini/) | [解决](cases/django__django-12308/swe/) | [目标](cases/django__django-12308/a7/) | FAILED |
| 44 | [django__django-16910](cases/django__django-16910/) | [解决](cases/django__django-16910/mini/) | [解决](cases/django__django-16910/swe/) | [解决](cases/django__django-16910/a7/) | VERIFIED |
| 45 | [sympy__sympy-20049](cases/sympy__sympy-20049/) | [空](cases/sympy__sympy-20049/mini/) | [回归](cases/sympy__sympy-20049/swe/) | [两者](cases/sympy__sympy-20049/a7/) | UNKNOWN |
| 46 | [scikit-learn__scikit-learn-12471](cases/scikit-learn__scikit-learn-12471/) | [解决](cases/scikit-learn__scikit-learn-12471/mini/) | [解决](cases/scikit-learn__scikit-learn-12471/swe/) | [解决](cases/scikit-learn__scikit-learn-12471/a7/) | VERIFIED |
| 47 | [pallets__flask-5063](cases/pallets__flask-5063/) | [两者](cases/pallets__flask-5063/mini/) | [目标](cases/pallets__flask-5063/swe/) | [目标](cases/pallets__flask-5063/a7/) | VERIFIED |
| 48 | [matplotlib__matplotlib-22711](cases/matplotlib__matplotlib-22711/) | [解决](cases/matplotlib__matplotlib-22711/mini/) | [解决](cases/matplotlib__matplotlib-22711/swe/) | [目标](cases/matplotlib__matplotlib-22711/a7/) | VERIFIED |
| 49 | [sphinx-doc__sphinx-8435](cases/sphinx-doc__sphinx-8435/) | [目标](cases/sphinx-doc__sphinx-8435/mini/) | [目标](cases/sphinx-doc__sphinx-8435/swe/) | [解决](cases/sphinx-doc__sphinx-8435/a7/) | VERIFIED |
| 50 | [django__django-15388](cases/django__django-15388/) | [解决](cases/django__django-15388/mini/) | [解决](cases/django__django-15388/swe/) | [目标](cases/django__django-15388/a7/) | FAILED |
| 51 | [matplotlib__matplotlib-24265](cases/matplotlib__matplotlib-24265/) | [解决](cases/matplotlib__matplotlib-24265/mini/) | [目标](cases/matplotlib__matplotlib-24265/swe/) | [目标](cases/matplotlib__matplotlib-24265/a7/) | VERIFIED |
| 52 | [pylint-dev__pylint-6506](cases/pylint-dev__pylint-6506/) | [解决](cases/pylint-dev__pylint-6506/mini/) | [解决](cases/pylint-dev__pylint-6506/swe/) | [目标](cases/pylint-dev__pylint-6506/a7/) | FAILED |
| 53 | [sympy__sympy-16106](cases/sympy__sympy-16106/) | [目标](cases/sympy__sympy-16106/mini/) | [目标](cases/sympy__sympy-16106/swe/) | [目标](cases/sympy__sympy-16106/a7/) | UNKNOWN |
| 54 | [matplotlib__matplotlib-23964](cases/matplotlib__matplotlib-23964/) | [解决](cases/matplotlib__matplotlib-23964/mini/) | [解决](cases/matplotlib__matplotlib-23964/swe/) | [解决](cases/matplotlib__matplotlib-23964/a7/) | VERIFIED |
| 55 | [sympy__sympy-21612](cases/sympy__sympy-21612/) | [目标](cases/sympy__sympy-21612/mini/) | [空](cases/sympy__sympy-21612/swe/) | [目标](cases/sympy__sympy-21612/a7/) | FAILED |
| 56 | [django__django-15213](cases/django__django-15213/) | [空](cases/django__django-15213/mini/) | [目标](cases/django__django-15213/swe/) | [目标](cases/django__django-15213/a7/) | UNKNOWN |
| 57 | [django__django-14534](cases/django__django-14534/) | [目标](cases/django__django-14534/mini/) | [解决](cases/django__django-14534/swe/) | [目标](cases/django__django-14534/a7/) | FAILED |
| 58 | [sympy__sympy-24102](cases/sympy__sympy-24102/) | [目标](cases/sympy__sympy-24102/mini/) | [目标](cases/sympy__sympy-24102/swe/) | [目标](cases/sympy__sympy-24102/a7/) | UNKNOWN |
| 59 | [django__django-13447](cases/django__django-13447/) | [解决](cases/django__django-13447/mini/) | [解决](cases/django__django-13447/swe/) | [解决](cases/django__django-13447/a7/) | FAILED |
| 60 | [scikit-learn__scikit-learn-13496](cases/scikit-learn__scikit-learn-13496/) | [解决](cases/scikit-learn__scikit-learn-13496/mini/) | [解决](cases/scikit-learn__scikit-learn-13496/swe/) | [解决](cases/scikit-learn__scikit-learn-13496/a7/) | VERIFIED |
| 61 | [sphinx-doc__sphinx-8474](cases/sphinx-doc__sphinx-8474/) | [空](cases/sphinx-doc__sphinx-8474/mini/) | [空](cases/sphinx-doc__sphinx-8474/swe/) | [目标](cases/sphinx-doc__sphinx-8474/a7/) | UNKNOWN |
| 62 | [django__django-14411](cases/django__django-14411/) | [目标](cases/django__django-14411/mini/) | [解决](cases/django__django-14411/swe/) | [解决](cases/django__django-14411/a7/) | FAILED |
| 63 | [django__django-11742](cases/django__django-11742/) | [目标](cases/django__django-11742/mini/) | [解决](cases/django__django-11742/swe/) | [两者](cases/django__django-11742/a7/) | FAILED |
| 64 | [pydata__xarray-5131](cases/pydata__xarray-5131/) | [解决](cases/pydata__xarray-5131/mini/) | [解决](cases/pydata__xarray-5131/swe/) | [解决](cases/pydata__xarray-5131/a7/) | VERIFIED |
| 65 | [sympy__sympy-18057](cases/sympy__sympy-18057/) | [空](cases/sympy__sympy-18057/mini/) | [目标](cases/sympy__sympy-18057/swe/) | [解决](cases/sympy__sympy-18057/a7/) | UNKNOWN |
| 66 | [pallets__flask-4045](cases/pallets__flask-4045/) | [目标](cases/pallets__flask-4045/mini/) | [目标](cases/pallets__flask-4045/swe/) | [目标](cases/pallets__flask-4045/a7/) | VERIFIED |
| 67 | [matplotlib__matplotlib-25442](cases/matplotlib__matplotlib-25442/) | [解决](cases/matplotlib__matplotlib-25442/mini/) | [解决](cases/matplotlib__matplotlib-25442/swe/) | [解决](cases/matplotlib__matplotlib-25442/a7/) | FAILED |
| 68 | [sympy__sympy-14024](cases/sympy__sympy-14024/) | [目标](cases/sympy__sympy-14024/mini/) | [空](cases/sympy__sympy-14024/swe/) | [目标](cases/sympy__sympy-14024/a7/) | UNKNOWN |
| 69 | [django__django-15790](cases/django__django-15790/) | [解决](cases/django__django-15790/mini/) | [解决](cases/django__django-15790/swe/) | [解决](cases/django__django-15790/a7/) | FAILED |
| 70 | [scikit-learn__scikit-learn-15512](cases/scikit-learn__scikit-learn-15512/) | [解决](cases/scikit-learn__scikit-learn-15512/mini/) | [解决](cases/scikit-learn__scikit-learn-15512/swe/) | [解决](cases/scikit-learn__scikit-learn-15512/a7/) | VERIFIED |
| 71 | [sympy__sympy-24909](cases/sympy__sympy-24909/) | [空](cases/sympy__sympy-24909/mini/) | [目标](cases/sympy__sympy-24909/swe/) | [目标](cases/sympy__sympy-24909/a7/) | FAILED |
| 72 | [sympy__sympy-21847](cases/sympy__sympy-21847/) | [解决](cases/sympy__sympy-21847/mini/) | [解决](cases/sympy__sympy-21847/swe/) | [目标](cases/sympy__sympy-21847/a7/) | FAILED |
| 73 | [pytest-dev__pytest-5103](cases/pytest-dev__pytest-5103/) | [目标](cases/pytest-dev__pytest-5103/mini/) | [目标](cases/pytest-dev__pytest-5103/swe/) | [目标](cases/pytest-dev__pytest-5103/a7/) | FAILED |
| 74 | [django__django-11583](cases/django__django-11583/) | [解决](cases/django__django-11583/mini/) | [解决](cases/django__django-11583/swe/) | [解决](cases/django__django-11583/a7/) | VERIFIED |
| 75 | [sympy__sympy-20322](cases/sympy__sympy-20322/) | [空](cases/sympy__sympy-20322/mini/) | [空](cases/sympy__sympy-20322/swe/) | [空](cases/sympy__sympy-20322/a7/) | UNKNOWN |
| 76 | [mwaskom__seaborn-3010](cases/mwaskom__seaborn-3010/) | [解决](cases/mwaskom__seaborn-3010/mini/) | [解决](cases/mwaskom__seaborn-3010/swe/) | [解决](cases/mwaskom__seaborn-3010/a7/) | FAILED |
| 77 | [django__django-17087](cases/django__django-17087/) | [解决](cases/django__django-17087/mini/) | [解决](cases/django__django-17087/swe/) | [解决](cases/django__django-17087/a7/) | FAILED |
| 78 | [django__django-13265](cases/django__django-13265/) | [目标](cases/django__django-13265/mini/) | [目标](cases/django__django-13265/swe/) | [目标](cases/django__django-13265/a7/) | UNKNOWN |
| 79 | [sphinx-doc__sphinx-11445](cases/sphinx-doc__sphinx-11445/) | [解决](cases/sphinx-doc__sphinx-11445/mini/) | [解决](cases/sphinx-doc__sphinx-11445/swe/) | [解决](cases/sphinx-doc__sphinx-11445/a7/) | VERIFIED |
| 80 | [sympy__sympy-15308](cases/sympy__sympy-15308/) | [目标](cases/sympy__sympy-15308/mini/) | [目标](cases/sympy__sympy-15308/swe/) | [目标](cases/sympy__sympy-15308/a7/) | VERIFIED |
| 81 | [django__django-12983](cases/django__django-12983/) | [解决](cases/django__django-12983/mini/) | [解决](cases/django__django-12983/swe/) | [解决](cases/django__django-12983/a7/) | VERIFIED |
| 82 | [matplotlib__matplotlib-25433](cases/matplotlib__matplotlib-25433/) | [解决](cases/matplotlib__matplotlib-25433/mini/) | [解决](cases/matplotlib__matplotlib-25433/swe/) | [解决](cases/matplotlib__matplotlib-25433/a7/) | FAILED |
| 83 | [sympy__sympy-13971](cases/sympy__sympy-13971/) | [解决](cases/sympy__sympy-13971/mini/) | [解决](cases/sympy__sympy-13971/swe/) | [解决](cases/sympy__sympy-13971/a7/) | VERIFIED |
| 84 | [django__django-11039](cases/django__django-11039/) | [解决](cases/django__django-11039/mini/) | [解决](cases/django__django-11039/swe/) | [解决](cases/django__django-11039/a7/) | FAILED |
| 85 | [scikit-learn__scikit-learn-10508](cases/scikit-learn__scikit-learn-10508/) | [目标](cases/scikit-learn__scikit-learn-10508/mini/) | [目标](cases/scikit-learn__scikit-learn-10508/swe/) | [目标](cases/scikit-learn__scikit-learn-10508/a7/) | VERIFIED |
| 86 | [django__django-11630](cases/django__django-11630/) | [目标](cases/django__django-11630/mini/) | [目标](cases/django__django-11630/swe/) | [两者](cases/django__django-11630/a7/) | UNKNOWN |
| 87 | [sphinx-doc__sphinx-7738](cases/sphinx-doc__sphinx-7738/) | [目标](cases/sphinx-doc__sphinx-7738/mini/) | [空](cases/sphinx-doc__sphinx-7738/swe/) | [目标](cases/sphinx-doc__sphinx-7738/a7/) | FAILED |
| 88 | [psf__requests-863](cases/psf__requests-863/) | [回归](cases/psf__requests-863/mini/) | [回归](cases/psf__requests-863/swe/) | [两者](cases/psf__requests-863/a7/) | VERIFIED |
| 89 | [pydata__xarray-4493](cases/pydata__xarray-4493/) | [空](cases/pydata__xarray-4493/mini/) | [目标](cases/pydata__xarray-4493/swe/) | [目标](cases/pydata__xarray-4493/a7/) | VERIFIED |
| 90 | [sphinx-doc__sphinx-8713](cases/sphinx-doc__sphinx-8713/) | [解决](cases/sphinx-doc__sphinx-8713/mini/) | [解决](cases/sphinx-doc__sphinx-8713/swe/) | [解决](cases/sphinx-doc__sphinx-8713/a7/) | VERIFIED |
| 91 | [sympy__sympy-12419](cases/sympy__sympy-12419/) | [解决](cases/sympy__sympy-12419/mini/) | [目标](cases/sympy__sympy-12419/swe/) | [目标](cases/sympy__sympy-12419/a7/) | UNKNOWN |
| 92 | [sympy__sympy-18698](cases/sympy__sympy-18698/) | [目标](cases/sympy__sympy-18698/mini/) | [解决](cases/sympy__sympy-18698/swe/) | [目标](cases/sympy__sympy-18698/a7/) | UNKNOWN |
| 93 | [sympy__sympy-13773](cases/sympy__sympy-13773/) | [目标](cases/sympy__sympy-13773/mini/) | [解决](cases/sympy__sympy-13773/swe/) | [目标](cases/sympy__sympy-13773/a7/) | VERIFIED |
| 94 | [scikit-learn__scikit-learn-13439](cases/scikit-learn__scikit-learn-13439/) | [解决](cases/scikit-learn__scikit-learn-13439/mini/) | [解决](cases/scikit-learn__scikit-learn-13439/swe/) | [解决](cases/scikit-learn__scikit-learn-13439/a7/) | UNKNOWN |
| 95 | [django__django-15819](cases/django__django-15819/) | [两者](cases/django__django-15819/mini/) | [目标](cases/django__django-15819/swe/) | [目标](cases/django__django-15819/a7/) | UNKNOWN |
| 96 | [pylint-dev__pylint-7993](cases/pylint-dev__pylint-7993/) | [解决](cases/pylint-dev__pylint-7993/mini/) | [解决](cases/pylint-dev__pylint-7993/swe/) | [解决](cases/pylint-dev__pylint-7993/a7/) | VERIFIED |
| 97 | [matplotlib__matplotlib-25498](cases/matplotlib__matplotlib-25498/) | [解决](cases/matplotlib__matplotlib-25498/mini/) | [解决](cases/matplotlib__matplotlib-25498/swe/) | [解决](cases/matplotlib__matplotlib-25498/a7/) | VERIFIED |
| 98 | [sympy__sympy-22840](cases/sympy__sympy-22840/) | [目标](cases/sympy__sympy-22840/mini/) | [目标](cases/sympy__sympy-22840/swe/) | [解决](cases/sympy__sympy-22840/a7/) | UNKNOWN |
| 99 | [sympy__sympy-18189](cases/sympy__sympy-18189/) | [解决](cases/sympy__sympy-18189/mini/) | [解决](cases/sympy__sympy-18189/swe/) | [解决](cases/sympy__sympy-18189/a7/) | VERIFIED |
| 100 | [django__django-11564](cases/django__django-11564/) | [目标](cases/django__django-11564/mini/) | [目标](cases/django__django-11564/swe/) | [目标](cases/django__django-11564/a7/) | FAILED |
