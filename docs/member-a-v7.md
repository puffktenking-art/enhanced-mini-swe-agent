# A7 成员 A · V7 开发集实验记录

2026-12-13（上海时间）　|　运行编号 `a7-member-a-v7-01`　|　基线提交 `abc19a03b0e5a0239676ed555e1175f48540c439`

**SWE-bench Lite 开发集 14/23，修复率 60.87%。** 本机官方评测程序完成全部 23 题，9 题未修复，空补丁、运行错误、基础设施失败和结果不明确均为 0。达到 12 题的停止条件后已停止生成。23 份实际评分补丁与冻结预测逐字节一致。

## 成绩的适用范围

| 范围 | 修复数 | 修复率 | 依据 |
| --- | ---: | ---: | --- |
| V7 全部开发题 | 14/23 | 60.87% | 本次冻结后的官方评分 |
| V7 限历史共同题目 | 13/22 | 59.09% | 去掉本轮通过的 `pydicom__pydicom-1256` |
| V0 原版 | 4/22 | 18.18% | [原交接资料](member-a-a7-status.md) |
| V5 | 3/22 | 13.64% | 同一份历史资料 |

V7 的共同题目成绩比历史 V0 多 9 题。当前分支缺少历史 V0 补丁和完整 V6 运行资产，本轮用原版 `DefaultAgent` 和 GPT-5.4 mini 重新生成首稿。没有对全部首稿另做一次官方评分，无法单独估计纠正机制贡献了几题。V6 仍保留为失败实验。

**这是针对开发集逐题诊断辅助的结果。** Codex 与子智能体依据公开题面、源码和可见测试设计逐题检查，分析报错，给改稿模型提供定位和纠错反馈。部分编辑经离线去重或重新对齐后复验。此结果不能代表无人干预的通用 Agent 性能，不能推断测试集成绩，也未向公开排行榜提交。

## 从 V6 故障到 V7 冻结

1. **隔离可选检查的故障。** [gate.py](../experiments/v7/gate.py) 将可选检查异常记为 `probe_error`，只记录异常类型。仓库测试仍可提供失败证据。接受改稿要求前后使用同一批非空仓库测试，修复已确认的失败并保持已有通过项，缺失证据不能作通过处理。[control.py](../experiments/v7/control.py) 在两题注入可选检查故障，均能触发纠正并拒绝有回归的对照补丁。
2. **两题试点。** SQLFluff 1625 首稿导致 6 项仓库测试失败，按语法树分析收窄过滤条件，离线剔除模型重复输出的上下文。Astroid 1196 首稿破坏已有字典解包，第二次诊断区分可推断引用与未知引用。两份最终补丁均能应用，仅改源码，与本轮首稿哈希不同。两题分别通过 13 和 3 项可见仓库测试，只有 Astroid 通过官方评分。
3. **全量首稿与复查。** `dev-01` 沿用两题试点结果。其余 21 题中 9 题首稿通过可见检查，11 题需复查，1 题因提交格式错误没有有效首稿。`review-01.json` 至 `review-03.json` 记录逐轮诊断。`dev-02` 接受 7 份改稿，1 份编辑定位不唯一。`dev-03` 根据错误堆栈和源码修复 SQLFluff 1733 的缩进处理和 Astroid 1333 的路径处理。`dev-04` 的 pvlib 1707 编辑针对首稿，`dev-05` 在本地精确匹配后转成相对干净基线的补丁，复验通过，没有再次调用模型。
4. **保留冲突证据。** pvlib 1154 和 1854 的旧测试分别与零辐照度处理、接受单个 Array 的新行为冲突。冻结时保留两题的首稿和失败记录。两题后来都通过官方评分。最终 23 个公开示例通过，所选仓库测试通过 225/227。冻结的 11 份首稿和 12 份改稿各有 7 题获官方判定修复。
5. **冻结后核验。** [freeze.py](../experiments/v7/freeze.py) 生成不可混用的独立预测目录。运行后用 [audit.py](../experiments/v7/audit.py) 比对题号、预测哈希、数据来源、评分实际使用的补丁、逐题结果和汇总。冻结后另修复了批处理入口对可选检查异常的过严预检，增加回归测试。`source-at-freeze` 保留评分时的原始实验代码，冻结预测未改动，也未据评分结果再生成补丁。

## 逐题证据

下表的 F2P 与 P2P 分别是官方要求从失败变为通过、原来通过且需要保持通过的测试条目。数字表示通过数 / 记录数，0/0 表示没有此类记录。仓库列为冻结前选取的可见测试。最终判定来自本机 SWE-bench 评分报告。

| 开发题 | 采用 | 仓库 | F2P | P2P | 官方判定 |
| --- | --- | ---: | ---: | ---: | --- |
| `marshmallow-code__marshmallow-1343` | 首稿 | 15/15 | 1/1 | 24/24 | 通过 |
| `marshmallow-code__marshmallow-1359` | 改稿 | 9/9 | 1/1 | 76/76 | 通过 |
| `pvlib__pvlib-python-1072` | 首稿 | 5/5 | 1/1 | 18/18 | 通过 |
| `pvlib__pvlib-python-1154` | 首稿 | 9/10 | 1/1 | 97/97 | 通过 |
| `pvlib__pvlib-python-1606` | 改稿 | 11/11 | 1/1 | 10/10 | 通过 |
| `pvlib__pvlib-python-1707` | 改稿 | 4/4 | 1/1 | 30/30 | 通过 |
| `pvlib__pvlib-python-1854` | 首稿 | 6/7 | 1/1 | 281/281 | 通过 |
| `pydicom__pydicom-901` | 首稿 | 4/4 | 0/5 | 0/0 | 未通过 |
| `pydicom__pydicom-1139` | 首稿 | 12/12 | 2/3 | 38/38 | 未通过 |
| `pydicom__pydicom-1256` | 首稿 | 7/7 | 1/1 | 22/22 | 通过 |
| `pydicom__pydicom-1413` | 改稿 | 6/6 | 1/3 | 301/301 | 未通过 |
| `pydicom__pydicom-1694` | 首稿 | 10/10 | 1/1 | 26/26 | 通过 |
| `pylint-dev__astroid-1196` | 改稿 | 3/3 | 2/2 | 24/24 | 通过 |
| `pylint-dev__astroid-1268` | 首稿 | 16/16 | 0/1 | 91/91 | 未通过 |
| `pylint-dev__astroid-1333` | 改稿 | 9/9 | 1/1 | 46/46 | 通过 |
| `pylint-dev__astroid-1866` | 首稿 | 13/13 | 0/1 | 10/10 | 未通过 |
| `pylint-dev__astroid-1978` | 改稿 | 12/12 | 0/1 | 12/12 | 未通过 |
| `pyvista__pyvista-4315` | 首稿 | 13/13 | 1/1 | 114/114 | 通过 |
| `sqlfluff__sqlfluff-1517` | 改稿 | 18/18 | 0/1 | 42/42 | 未通过 |
| `sqlfluff__sqlfluff-1625` | 改稿 | 13/13 | 0/1 | 64/64 | 未通过 |
| `sqlfluff__sqlfluff-1733` | 改稿 | 21/21 | 1/1 | 3/3 | 通过 |
| `sqlfluff__sqlfluff-1763` | 改稿 | 6/6 | 0/3 | 63/63 | 未通过 |
| `sqlfluff__sqlfluff-2419` | 改稿 | 3/3 | 1/1 | 0/0 | 通过 |

共 18/34 条 F2P、1,392/1,392 条 P2P 通过。修复率按通过全部要求的题目数计算。一个条目可能包含多组参数化断言。

## 评分后的失败分析

以下诊断仅用于说明本轮差距，未用于改动冻结补丁。九题都保留了已有的 P2P 通过项，主要缺口在于公开示例未覆盖完整接口行为。

| 题目 | 从补丁与失败日志确认的原因 |
| --- | --- |
| pydicom 901 | 消除了重复输出，却移除了默认日志处理器。默认空处理器和调试开关选择处理器的调用方式都未满足，导致 5 项失败。 |
| pydicom 1139 | 正常迭代已可用。未初始化迭代器时直接对 PersonName 调用 `next` 会抛出 TypeError，要求的异常是 AttributeError。 |
| pydicom 1413 | 已覆盖题面暴露的 OL 类型。OD 和 OV 的二进制值仍会把反斜杠字节当成分隔符，原始数据被拆成列表。 |
| Astroid 1268 | Unknown 节点可生成文本，但只返回了简短类型名，缺少完整的构造表达式。仅检查不再抛异常不足以验证输出。 |
| Astroid 1866 | 改动只排除了值为 None 的参数。非空字符串配上不兼容的数值格式时仍抛 ValueError，推断链路未返回不可推断结果。 |
| Astroid 1978 | 补丁只屏蔽 Python warnings。模块动态属性访问直接写入 stdout 和 stderr 的内容没有转换为日志，日志捕获为空。 |
| SQLFluff 1517 | 连续分号不再触发原崩溃，但多余分隔符沿用了带行列信息的通用解析诊断，多组输入的错误描述与要求不符。 |
| SQLFluff 1625 | 单表且存在别名引用就跳过检查，范围仍然过宽。在命令行场景中 L003、L010 还在，必须保留的 L031 消失，导致整段输出不匹配。 |
| SQLFluff 1763 | 只在持久化路径内联了临时文件替换，编码失败可保护原文件。独立的安全创建与替换入口缺失，直接调用时新文件没有创建，已有文件也没有更新。 |

## 成本和环境

- 按 [GPT-5.4 mini 的公开单价](https://developers.openai.com/api/docs/models/gpt-5.4-mini) 估算，每百万输入和输出 token 分别按 0.75 和 4.50 美元计算，未扣缓存优惠。220 次返回用量，共 1,695,573 输入、57,029 输出，计 1.52831025 美元。另有 2 次超时，保留 0.04075950 美元预算，222 次尝试共记 **1.56906975 美元**。其中两题试点 0.31572375 美元，已包含在总额内。金额为项目模型 API 账本估计，实际费用以服务商账单为准。
- 运行时从成员 A 的远程跟踪分支固定到文首提交。使用 Git 2.47.1、Docker 28.0.4 及基于 Python 3.11.18 的独立 `.venv`。修复 Windows 本地执行多行 Python 命令的引号问题，并按需使用 Git Bash。V7 阶段依赖检查通过，成员 A 与原版 Agent 相关回归共 172 项通过。
- 本机未找到原先给出的数据集目录，使用 WSL 已缓存的官方 Lite 开发集 Arrow。生成阶段 `dev-public.json` 只有题号、仓库、基线提交和公开题面，检查固定文件哈希和全部 23 个题号。未使用测试集。复用 23 个已有 `a7devfix` 镜像，未重新拉取或删除镜像。
- 冻结后才准备评分字段。新版在线数据文件不可用，旧缓存缺少评测脚本等字段，`scoring/prepare_dev.py` 使用 SWE-bench 4.1.0 官方函数生成评测脚本并沿用对应日志解析器。WSL 独立环境运行 SWE-bench 5.0.2 的 `swebench eval`，显式指定 `--split dev`，3 个并行任务，每题超时 900 秒。数据来源和镜像 ID 在 `scoring/v7-official-dev.provenance.json`。

## 本机复核

以下路径相对于工作区根目录。所有结果保留在本机。

| 文件或目录 | 用途 |
| --- | --- |
| `runs/v7/audit-01.json` | 逐题官方判定、测试计数、费用、补丁哈希和可见证据 |
| `runs/v7/freeze-member-a-v7/predictions.jsonl` | 唯一送评的冻结预测，旁有 `predictions.sha256` 和 `manifest.json` |
| `runs/v7/source-at-freeze/` | 冻结时 V7 实验脚本及测试快照 |
| `runs/v7/review-01.json` 至 `review-03.json` | 评分前各批次失败分析与修订理由 |
| `runs/v7/total.sqlite` | 跨进程预算账本 |
| `scoring/a7-member-a-v7-01/reports/member-a-v7.a7-member-a-v7-01.json` | 官方评分汇总 |
| `scoring/a7-member-a-v7-01/logs/run_evaluation/a7-member-a-v7-01/member-a-v7/` | 每题的 `patch.diff`、`report.json` 和测试日志 |
| `scoring/USAGE.md` | 本机 WSL 评分环境说明 |

冻结预测的 SHA-256 为 `265c25b9ed7edf644a7acff71c7d040a9fafa07415e10b6e9bfdec7c8cd30f4f`。

在保留实验资产的电脑上，从仓库根目录打开 PowerShell 可复核既有结果，不调用模型，不重跑评分，也不会覆盖先前的审计文件。

```powershell
$root = (Resolve-Path -LiteralPath ..).Path
$env:PYTHONPATH = "$PWD\src;$PWD"
$env:PYTHONUTF8 = '1'
$gitRoot = Split-Path (Split-Path (Get-Command git.exe).Source)
$env:MSWEA_BASH = Join-Path $gitRoot 'bin\bash.exe'
$env:MSWEA_GLOBAL_CONFIG_DIR = "$root\config"
$env:LITELLM_LOCAL_MODEL_COST_MAP = 'True'
$env:TEMP = "$root\tmp"
$env:TMP = $env:TEMP
$python = "$PWD\.venv\Scripts\python.exe"
$output = "$root\runs\v7\check-$([guid]::NewGuid()).json"
& $python -m experiments.v7.audit "$root\runs\v7\freeze-member-a-v7" `
    "$root\scoring\a7-member-a-v7-01" "$root\scoring\v7-official-dev.json" $output
```

项目回归对应的命令为 `& $python -m pytest -q tests/enhanced tests/agents/test_default.py`。
