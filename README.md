# A7-Lite

单个 DeepSeek Flash Agent 在固定的公开仓库版本上读取、定位、编辑、验证和提交。代码来自本次独立实现，旧团队各版本号记录在 [baseline.json](baseline.json)。旧版的成绩只作历史参考。

## 先看已有结果

- [三道 Dev 判分表](runs/20261213-170926-575222-full/report.md)
- [逐题诊断与改进方向](runs/20261213-170926-575222-full/诊断.md)

这些本地文件在 Git 忽略目录，换机需另行保存。每道题的 events.jsonl 包含工具输入、输出摘要、模型用量、检查、编辑快照和提交审查。v1.diff 等是中间候选，final.diff 是最终选择。predictions.jsonl 供独立判分。日志可能含仓库内容，公开分享前需要脱敏。

## Windows 快速使用

在 VS Code 打开 D:\projects\nlp\A7-Lite，选择 D:\projects\nlp\conda\envs\nlp\python.exe。新建 PowerShell 终端，若有旧 Conda 启动脚本报错，使用 powershell -NoProfile。下列命令在本目录执行。

```powershell
.\a7.ps1 check
.\a7.ps1 test
.\a7.ps1 docker
.\a7.ps1 report -RunName 20261213-170926-575222-full
```

分别为校验本地 Git 数据、离线单元测试、容器导入与定位检查、查看已有结果。这些操作无需 API。若系统限制脚本执行，可以单次启动 `powershell -NoProfile -ExecutionPolicy Bypass -File .\a7.ps1 test`。

**只有 run 命令会调用付费模型。** 将一行密钥存入 secrets/deepseek.txt 或在进程中设置 DEEPSEEK_API_KEY，环境变量优先。配置文件和日志不需要密钥。不要提交密钥、历史轨迹或运行目录。

单题和三题命令二选一。每次 run 创建新的目录，前一轮不会覆盖。每轮有独立预算，重跑会重新计费。

```powershell
.\a7.ps1 run -Profile full -Task pydicom__pydicom-1694
.\a7.ps1 run -Profile full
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

四组使用同一循环，basic 是本项目的简化对照。若要和上游 mini 或旧 ABC 对比，需另外运行相同模型同预算的上游版本。search 与 loop 用于比较加入测试返修后的效果。系统不含 Embedding。没有独立的多模型委派。full 的 VERIFIED 仅代表公开检查满足证据规则，未知或目标仍失败时可能保留非空候选。若只剩明确引入回归的候选，则不导出该候选。

## 实现与限制

- [入口](run.py) 加载 [配置](configs/dev.toml)，默认离线，只有 --live 允许发起请求。用本地时间换算北京时段估价，按高峰价和请求字节数保守预留。节假日、实际计量与缓存可能影响金额，最终以平台账单为准。限额按一次运行设置，不跨次累计。
- [主循环](src/a7lite/agent.py) 处理工具、上下文、复查、选择。每题最多 40 次模型请求、8 次容器检查。时间限制在步骤边界检查，已启动的 I/O 或清理可能多耗时。
- [导航](src/a7lite/retrieval.py) 提取题面符号和堆栈、BM25 排名、按名称估计一跳调用关系。动态派发无法完全解析。阅读按需取行。初始索引限 Python。
- [编辑](src/a7lite/workspace.py) 直接读取 base_commit 的 Git 对象，使用内存快照。只允许编辑已有的生产 Python 文件，要求唯一匹配与语法有效。不会直接修改开发题仓库。
- [验证](src/a7lite/verification.py) 在新容器核对文件树。生成阶段的 Python 探针和指定 pytest 均不挂载宿主机目录，不联网。命令结果不能替代独立判分。现阶段自写检查无法稳定区分测试本身的错误和产品缺陷。
- [模型](src/a7lite/deepseek.py) 仅对接 DeepSeek Flash 非思考模式。请求内容可能包含公开题面和所读代码。当前只对公开 SWE-bench 仓库使用。
- [评测](scripts/grade-dev.sh) 调用已有 SWE-bench 5.0.2，使用本地 Lite Dev 数据。完整 Dev 有 23 题，运行 3 题时上游报告会列另 20 题未提交。汇总按本轮计划题目计算。

本机沿用上级目录的 activate-nlp.ps1、benchmark-dev/<id>/task.json、repo/、bench/data/swe-bench-lite-dev.jsonl、A7_runtime/.venv 和 docker-d 镜像。Linux 机器需另备匹配的数据与镜像、Python 3.11+、httpx 和 Git，可以用 python -B run.py --data 路径 --profile full --live。评测时可设 HARNESS_PY 和 DEV_DATA 指向已有 Linux 环境与 Dev JSONL。
