# Algo+L1 自适应验证与同条件对照

## 官方配置记录

| 基线 | 官方 SWE-bench 设置 | 本地版本 |
|---|---|---|
| mini-SWE-agent | `DefaultAgent` 加 `swebench.yaml`。250 步、每题 3 美元、Docker 命令超时 60 秒，模型通过 Bash 提交补丁。 | mini-SWE-agent 2.4.6。上游 tag 对应 `a83fcae82d2a08f0ee0c688f9d137b3566c097f8`。 |
| SWE-agent | `default.yaml` 启用 Bash、代码编辑、提交复查和 function calling。提示要求修复前后复跑复现脚本。模型类默认每题 3 美元，调用上限 0 表示不限，工具默认每次 30 秒、累计 1800 秒。 | SWE-agent 1.1.0 源码提交 `3ea751c087f32b16e039a2233dd6eefecef325d5`。 |

[Mini 2.4.6 官方配置](https://github.com/SWE-agent/mini-swe-agent/blob/v2.4.6/src/minisweagent/config/benchmarks/swebench.yaml) · [SWE-agent 官方默认配置](https://github.com/SWE-agent/SWE-agent/blob/3ea751c087f32b16e039a2233dd6eefecef325d5/config/default.yaml) · [SWE-agent 模型配置](https://github.com/SWE-agent/SWE-agent/blob/3ea751c087f32b16e039a2233dd6eefecef325d5/sweagent/agent/models.py)

## 本轮实验协议

固定历史 Test30 中已缓存镜像的五题、各题原始 `base_commit`、源码树、`a7base` 任务镜像和同一 SWE-bench harness。五题是 Astropy 14182、Django 11564、pytest 7490 和 8365、SymPy 13971。这组题已用过，适合检查新算法和接线。使用历史 Algo 的 SophNet Chat Completions 配置及密钥，模型显式固定为 `DeepSeek-V4.1-Flash-1214`。按同一 SophNet 参考费率统计推理费，每题上限 ¥1，每组 ¥5，输出上限 8192 token，每题最多 250 次模型调用和约 600 秒。四组使用相同的 API 重试和限额计算。B/C 检索和现有 L1 路由沿用原来的配置。

`AlgoL1Adaptive` 只增加 `adaptive_verify`。在 Agent 已发出 `submit` 且当前补丁已有复现证据时，依据尚未检查的改动函数和选项、以及实际需要的容器检查次数，为原有回归测试重新排序；最多新选两项，计入原有 12 次检查额度。原版和补丁用同一个测试规格。确认回归会给 Agent 返回目标和失败信息。达到配对证据条件才跳过 Algo 的额外模型复查。证据不足时保留复查，最终由 Agent 提交。静态函数和选项匹配是筛选测试的依据，最终结果由独立 harness 决定。

Mini 使用现有原版循环和 Windows/WSL Docker 桥接。SWE-agent 使用官方循环、工具、提示词和提交复查，用同一个 `Flash` 请求适配器计费。SWE-ReX 需要它自己的容器通信，首次可能构建额外运行层。A7-Lite 的 12 次检查额度适用于结构化检查工具。Mini 和 SWE 的 Bash 自行决定运行哪些测试，三组共用的是模型额度、任务和判分口径。API 费用由本地 token 记录估算，账单由 SophNet 确定。

## PowerShell 入口

```powershell
cd D:\projects\nlp\A7-Lite
# 无 API 预检
.\dev5.ps1 AlgoL1Adaptive -MatchedPilot
.\dev5.ps1 Mini -MatchedPilot
.\dev5.ps1 SWE -MatchedPilot

# 每次只启动一组。默认跑完自动判分。
.\dev5.ps1 AlgoL1Adaptive -MatchedPilot -Live
.\dev5.ps1 AlgoL1 -MatchedPilot -Live
.\dev5.ps1 Mini -MatchedPilot -Live
.\dev5.ps1 SWE -MatchedPilot -Live
```

推荐先看新旧 Algo+L1 的差异，再补 Mini 和 SWE 对照。上面四条 `-Live` 每组各有 ¥5 参考费用上限。保留每次输出的 `Run:` 目录名。单独补判和生成配对表均无需 API。

本机已确认五个 `a7base` 任务镜像在 `docker-d` 中。SymPy 13971 的本地源码树验证通过，历史 Algo+L1 补丁由当前 harness 复判为 `resolved`。这些检查的 API 用量为零。

```powershell
.\a7.ps1 grade -RunName 新版目录
.\a7.ps1 dev-compare -RunName 新版目录 -Baseline 旧AlgoL1目录
.\a7.ps1 dev-compare -RunName 新版目录 -Baseline Mini目录
.\a7.ps1 dev-compare -RunName 新版目录 -Baseline SWE目录
```

每个配对表另存为新版运行目录下的 `comparison-vs-对照组目录.md`。表内统计官方通过、模型请求、工具调用、运行时间、统一费率总额和每解一题费用。SWE-ReX 首次构建的本地时间也体现在运行耗时里，比较推理热启动耗时时应单列这部分。

SWE 使用 `D:\projects\nlp\A7_runtime\swe-agent-venv` 下的独立 Linux 环境。需要重装时，在已有 `docker-d` 发行版里运行下列命令，工作文件都指向 D 盘。

```bash
cd /mnt/d/projects/nlp
export TMPDIR="$PWD/A7-Lite/tmp" PIP_CACHE_DIR="$PWD/A7-Lite/tmp/pip"
./A7_runtime/.venv/bin/python -m venv ./A7_runtime/swe-agent-venv
./A7_runtime/swe-agent-venv/bin/python -m pip install ./SWE-agent
```
