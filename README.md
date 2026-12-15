# A7-Lite

五题对照实验请看 [Mini 和 P2.1 运行说明](DEV5.md)。`.\dev5.ps1 P21` 只做本地检查，显式加 `-Live` 才会付费运行。

单个 DeepSeek Flash Agent 在固定的公开仓库版本上读取、定位、编辑、验证和提交。V1 移植了团队的部分模块，保留 Lite 的内存工作区和单一主循环。历史实验版本见 [baseline.json](baseline.json)。

## 12 月 13 日实验版本

- `a7-lite-v0` 保存最初 18 个项目文件。`a7-lite-v1-pilot` 保存本次审查时的集成代码和运行入口。部分实验在此之前完成，每轮以各自的 settings.json 和轨迹为准。
- `feature/lite-v1` 当前分支让 B 的二次定位独立于 C 的诊断展示，让 A 的覆盖提示独立于 4.6 的提交复查。4.6 按检查身份保护已通过行为，候选证据不全时保留不丢失已有通过项的版本。
- `./a7.ps1 audit` 仅用本地源码索引、快照和已有日志生成 [离线核查表](reports/offline-audit.md)。不启动模型、Docker 或正式判分。该表使用本机的 function-targets.json 作事后核对，线上模型看不到标注。
- 代码来源为团队仓库 [A 的 Issue 解析及检查设计](https://github.com/puffktenking-art/enhanced-mini-swe-agent/tree/f6fbf7ddaaf366b04be88b60a947248d05e4f75e)、[B 的词法评分、V3-C 和 V5](https://github.com/puffktenking-art/enhanced-mini-swe-agent/tree/d0919ba6f929656188e2384bb8e6dc89e9871470/src/minisweagent/enhanced/repository)、[C 的日志解析和编辑恢复](https://github.com/puffktenking-art/enhanced-mini-swe-agent/tree/3acd06629145c99637f2e487546a463e322bd379/src/minisweagent/enhanced)。适配版调整了索引、证据和提交接口，未使用 Embedding 或额外模型。

## 原版 mini 和 mini + Hybrid V2 对照

旧基线未隔离 Git 历史。下面的 PowerShell 命令检查五道 Dev 题及初始提示，不调用模型。

```powershell
.\dev5.ps1 P0
```

以下命令会使用 DeepSeek 和已有 Docker 镜像，先运行隔离的原版，再运行增强组。若已有隔离的五题 Mini 报告，只执行第二条。沿用 40 步、每题 600 秒、单题上限 1 元和每批上限 5 元。模型、题目顺序、版本、模板或预算不一致时会中止。

```powershell
.\dev5.ps1 Mini -Live
.\dev5.ps1 P0 -Live
```

独立判分后自动生成 `runs/<增强组目录>/mini-comparison.md`。如需重新汇总，使用 `.\a7.ps1 mini-compare -RunName <增强组目录名>`。实际操作时替换尖括号及其内容。

两组都使用 mini 自带的 DefaultAgent、SWE-bench 模板和相同的 DeepSeek 适配器。增强组只在首条用户消息的题面后附加一次导航提示，随对话历史保留。检索只读基准源码和题面，不接入 A7-Lite 的主循环、失败后重定位、其他验证或提交模块。可以在每道题的 `navigation.json` 核对附加内容。使用 `run -Variant hybrid-v2` 会切换到 A7-Lite 主循环，不能隔离检索模块的贡献。

比较同题官方通过数与整轮模型费用。按相同的配置高峰单价重算两组费用，保留各自缓存命中情况，另列原时段估算。通过数增加且统一费率总额不增才算达到本批目标。缓存状态、服务端变化和采样随机性仍会影响结果，五题仅作初步验证。

## B 4.2 的 Hybrid V2 实验

原 Hybrid 保存在本地提交 `3b64558`。第二批评测前固定的 V2 为 `68ebdc7`。默认配置仍使用 Lite，`-Variant hybrid` 和 `-Variant hybrid-v2` 分别选择两版。使用 B+C 或全量配置时可单独加 `-Enable hybrid-v2`。两个 Hybrid 开关互斥。

V2 复用原候选，在最多六个候选文件中去掉路径、类名前缀后重算函数相关性，参考同文件、名称无歧义的一层调用关系。它会降低构造函数的加分，避免类和它的方法重复占位。首轮包含三个主要位置，另附最多两条线索。额外行受 580 字符的总长度限制，主位置始终保留完整。事件日志中分别查看 `hits`、`supplemental` 和 `local_candidates`。

以下命令只使用 D 盘本地数据，不需要 API 或 Docker。每条命令各自独立。旧的 `locate` 和报告文件不受影响。

```powershell
.\a7.ps1 test
.\a7.ps1 check -Variant hybrid-v2
.\a7.ps1 locate-v2 -Split dev
.\a7.ps1 locate-v2 -Split first30
.\a7.ps1 locate-v2 -Split second30
```

输出保存在 `reports/navigation-v2-<批次>.md` 和同名 JSON 文件。Dev 和第一批部分案例参与了规则设计。第二批来自 `bench/runs/b42-v3-test30/test30.json`，与第一批同一组仓库、不同题目和提交。四个版本共用评分标准，V1 使用历史记录。检索仅接收题面和基准源码，所有排序结束后才用参考补丁评分。首轮可见表示导航正文出现任一目标函数的路径、起始行和限定名，含补充项。它和前三命中分开统计。两者都不能直接推断最终修复率或 API 费用。

## B 4.2 的 Hybrid 实验

Hybrid 仅替换第一次请求前的定位和提示文本。它在本地分别取 Lite 和按旧 4.2 思路提取的定义各前 32 项，合并同一位置，补充有明确证据的候选。报错行、方法名、构造调用及输入选项的分支判断可改变排名。导入和类内关系只加分，不占保留席位。日志中 `retrieval.local_candidates` 最多存 8 个位置，`hits` 是给模型的前三个位置。模型需要时仍可读源码、继续搜索。没有 Embedding 或额外推理请求。

在本目录的 PowerShell 中运行离线对比和入口检查。

```powershell
.\a7.ps1 locate
.\a7.ps1 check -Profile full -Variant hybrid -MaxChecks 12
```

查看 [Dev 逐题排名及三行提示](reports/navigation-dev.md)。复现对比依赖上一级目录中的 benchmark-dev、bench 的题目与历史 V1 轨迹、b42_scoring.py 和本地源码及分词缓存。常规 Agent 运行不读取参考补丁。离线评分在定位完成后才读取参考改动作为答案。Dev 题参与了规则设计，成绩不能直接当成独立测试集上的修复率。

以下命令由你手动启动，会使用 DeepSeek API 和 Docker。和已有 `b` 的 12 次检查组对比时，请保持题目、模型和预算一致。`MaxChecks` 限制验证次数，模型请求次数另计。

```powershell
.\a7.ps1 run -Profile full -Variant hybrid -MaxChecks 12
```

如需与 C 或全部模块一起跑，分别用 `-Variant bc -Enable hybrid` 或 `-Variant full -Enable hybrid`。去掉 `-Enable hybrid` 即回到原先的 Lite 定位。

## 先看已有结果

- [三道 Dev 判分表](runs/20261213-170926-575222-full/report.md)
- [逐题诊断与改进方向](runs/20261213-170926-575222-full/诊断.md)

这些本地文件在 Git 忽略目录，换机需另行保存。每道题的 events.jsonl 包含工具输入、输出摘要、模型用量、检查、编辑快照和提交审查。v1.diff 等是中间候选，final.diff 是最终选择。predictions.jsonl 供独立判分。日志可能含仓库内容，公开分享前需要脱敏。

## Windows 快速使用

在 VS Code 打开 D:\projects\nlp\A7-Lite，选择 D:\projects\nlp\conda\envs\nlp\python.exe。新建 PowerShell 终端，若有旧 Conda 启动脚本报错，使用 powershell -NoProfile。下列命令在本目录执行。

```powershell
.\a7.ps1 check
.\a7.ps1 test
.\a7.ps1 replay
.\a7.ps1 docker
.\a7.ps1 report -RunName 20261213-170926-575222-full
```

分别为校验本地 Git 数据、离线单元测试、历史轨迹离线回放校验、容器导入与定位检查、查看已有结果。这些操作无需 API。若系统限制脚本执行，可以单次启动 `powershell -NoProfile -ExecutionPolicy Bypass -File .\a7.ps1 test`。

**只有 run 和 mini 命令会调用付费模型。** 默认通过官方 DeepSeek 直连运行 deepseek-flash，密钥沿用 secrets/deepseek.txt 或 DEEPSEEK_API_KEY。显式传入 -ApiProvider openai 或 -ApiProvider deepseek 可复现实验曾使用的 Sub2API 两个入口。dev5.ps1 支持相同参数。

代理费用按本地参考费率估算。若已知代理费率，可在 configs/dev.toml 的 [proxy_rates] 下按模型入口填写 deepseek 或 openai，对应的三个数依次为每百万非缓存输入、缓存输入和输出 token 的人民币单价。原版 mini 和增强版采用同一入口和费率才可进行成本对照。

单题、默认三题或全量 Dev 命令按需选择。每次 run/mini 创建新的目录，前一轮不会覆盖。每轮有独立预算，重跑会重新计费。

```powershell
.\a7.ps1 run -Profile full -Variant full -Task pydicom__pydicom-1694
.\a7.ps1 run -Profile full -Variant full
.\a7.ps1 run -Profile full -Variant full -AllDev
.\a7.ps1 mini
.\a7.ps1 mini -AllDev
```

其中 `-AllDev` 会运行上级目录 `benchmark-dev` 中的全部 Dev 题（目前共 23 题，也可直接修改 `configs/dev.toml` 的 `dev` 列表，或用 `-Tasks "id1,id2"` 指定多题，用 `-MaxChecks 12` 调整检查上限）。`mini` 使用未修改的原版 `mini-swe-agent`（`DefaultAgent` + `swebench.yaml` + `docker-d`）配合相同的 `deepseek-flash` 模型与步数/费用上限做同条件对照，跑出的目录同样支持 `.\a7.ps1 grade -RunName RUN_NAME` 与 `.\a7.ps1 report -RunName RUN_NAME`。

## 消融开关（A / B4.2 / C / B4.6）

默认在 `feature/lite-v1` 使用 `-Variant full`（V1 全量模块）；冻结的 V0 保存在 `a7-lite-v0` 标签，也可用 `-Variant v0` 直接跑 V0 对照。支持通过 `-Variant`、`-Enable`、`-Disable` 做细粒度消融：

|参数|含义|
|---|---|
|`-Variant v0`|原版 V0 轻量基线（关闭全部扩展模块）|
|`-Variant plain`|当前统一主循环关闭全部增强，仍保留基础检索和配对检查。与 b 对比可单独检验 4.2 的增量。v0 另有旧版重试与选择规则。|
|`-Variant b`|plain + B 4.2（`rank`, `focus`, `links`, `trace`, `followup`）|
|`-Variant hybrid`|与 b 共用后续流程，仅改首次定位与前三条提示|
|`-Variant hybrid-v2`|冻结的 Hybrid V2 定位基线（`src/a7lite/navigation/hybrid_v2.py` 保持不变）|
|`-Variant v2-qual`|Hybrid V2 + 4.6.1 测试有效性预检（`qualify`：拦截缺失测试路径与无效构造探针，避免误触发二次定位）|
|`-Variant v2-diff`|Hybrid V2 + 4.6.1~4.6.3 差分归因与证据隔离（`qualify`, `diff_verify`, `evidence_lite`，配对预算保护）|
|`-Variant v2-lite46`|Hybrid V2 + 完整 4.6 Lite 验证与提交控制（`lite46`：`qualify`, `diff_verify`, `evidence_lite`, `auto_submit`）|
|`-Variant bc`|B 4.2 + C（`validate`, `recover`, `diagnose`）|
|`-Variant abc`|B 4.2 + C + A（`parse`, `tests`, `probe`, `coverage`）|
|`-Variant full`|完整 V1（A + B 4.2 + C + B 4.6 `evidence`, `frontier`, `review`）|
|`-Enable / -Disable`|按组名（`a,b42,c,b46,lite46`）或单模块开关逗号拼接覆盖|

先离线确认生效开关（不花钱）：

```powershell
.\a7.ps1 check -Profile full -Variant v2-lite46
.\a7.ps1 replay-46
```

以终端 Run 行最后一段目录名替换下面的 RUN_NAME。grade 使用已有 WSL docker-d 里的 SWE-bench 环境，对 Dev 预测独立判分并输出 Markdown。若已经判过，只用 report。

```powershell
.\a7.ps1 grade -RunName RUN_NAME
.\a7.ps1 report -RunName RUN_NAME
```

## 四个配置

|参数|导航|可见测试|提交|
|---|---|---|---|
|basic|字面搜索|禁用|导出当前修改|
|search|题面提示、BM25、AST 和按需调用关系|禁用|导出当前修改|
|loop|同 search|当前工作版本测试，可返修|导出当前修改|
|full|同 search|原版与候选配对，按补丁和输入缓存|统一复查和候选选择|

四组使用同一循环，basic 是本项目的简化对照。search 与 loop 用于比较加入测试返修后的效果。full 的 VERIFIED 仅代表公开检查满足证据规则。启用 frontier 时，若所有非空候选都引入回归，会导出带 REGRESSION 标记的候选供核查。请勿自动合并。关闭 frontier 时旧选择器可能返回空补丁。

## 实现与限制

- [入口](run.py) 加载 [配置](configs/dev.toml)，默认离线，只有 --live 允许发起请求。用本地时间换算北京时段估价，按高峰价和请求字节数保守预留。节假日、实际计量与缓存可能影响金额，最终以平台账单为准。限额按一次运行设置，不跨次累计。
- [主循环](src/a7lite/agent.py) 处理工具、上下文、复查、选择。当前默认每题最多 40 次模型请求、12 次容器检查，批次上限 ¥5。复现早期检查上限请用 `-MaxChecks 8`。时间限制在步骤边界检查，已启动的 I/O 或清理可能多耗时。
- [导航](src/a7lite/retrieval.py) 提取题面符号和堆栈、BM25 排名、按名称估计一跳调用关系。动态派发无法完全解析。阅读按需取行。初始索引限 Python。
- [编辑](src/a7lite/workspace.py) 直接读取 base_commit 的 Git 对象，使用内存快照。只允许编辑已有的生产 Python 文件，要求唯一匹配与语法有效。不会直接修改开发题仓库。
- [验证](src/a7lite/verification.py) 在新容器核对文件树。生成阶段的 Python 探针和指定 pytest 均不挂载宿主机目录，不联网。命令结果不能替代独立判分。现阶段自写检查无法稳定区分测试本身的错误和产品缺陷。
- [模型](src/a7lite/deepseek.py) 仅对接 DeepSeek Flash 非思考模式。请求内容可能包含公开题面和所读代码。当前只对公开 SWE-bench 仓库使用。
- [评测](scripts/grade-dev.sh) 调用已有 SWE-bench 5.0.2，使用本地 Lite Dev 数据。完整 Dev 有 23 题，运行 3 题时上游报告会列另 20 题未提交。汇总按本轮计划题目计算。

本机沿用上级目录的 activate-nlp.ps1、benchmark-dev/<id>/task.json、repo/、bench/data/swe-bench-lite-dev.jsonl、A7_runtime/.venv 和 docker-d 镜像。Linux 机器需另备匹配的数据与镜像、Python 3.11+、httpx 和 Git，可以用 python -B run.py --data 路径 --profile full --live。评测时可设 HARNESS_PY 和 DEV_DATA 指向已有 Linux 环境与 Dev JSONL。
