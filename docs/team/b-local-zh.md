# B 的本机实验和复核

本机的代码仓库位于 `E:\course files\NLP_B\enhanced-mini-swe-agent`。环境、数据和测试快照在 `E:\DockerData\NLP_B`。镜像由该盘的 Docker Desktop 管理。下列命令适用于已准备好的本机环境。Linux 环境另见 [服务器说明](b-server-zh.md)。

日志、轨迹、评测报告、账本和临时文件分别保存在 `E:\course files\NLP_B\artifacts` 下的 `logs`、`runs`、`reports`、`accounting`、`tmp`。本机 `$BData` 下的这五个同名入口是指向工作区的目录联接，两条路径指向同一份数据。其他机器可直接使用自己的数据目录。环境脚本不创建联接，也不移动已有数据。不要将 artifacts、私有配置或密钥加入 Git。

## 不调用模型的检查

在仓库根目录新开 PowerShell。点加载脚本仅设置当前会话，显示所用代码及数据目录。它不会加载密钥。

~~~powershell
. .\bench\scripts\b-env.ps1
$TempRun = Join-Path "$BData\tmp" ([guid]::NewGuid().ToString("N"))
& $BRunner -B -m pytest -q -ra -p pytest_asyncio.plugin --basetemp $TempRun -o "cache_dir=$BData\cache\pytest" tests/enhanced bench/scripts --ignore=tests/enhanced/test_mini_bc.py --ignore=tests/enhanced/test_wsl_docker.py --ignore=bench/scripts/test_b_paired.py
~~~

纯 B 目录没有 C 的 patch、contracts 和版本管理实现。可选依赖缺失产生的 skip 不计作通过。复核组合代码时先用 `stage_team.py` 将已提交的源码组合到一个**新**目录，或用 `-Snapshot` 读取已有快照。脚本只读指定提交，遇到不同内容的同名文件即中止。每份组合根目录有 `team.json`，包含完整提交号。

~~~powershell
. .\bench\scripts\b-env.ps1 -Snapshot bc09
Get-Content -LiteralPath "$BStage\team.json"
$env:B_PAIRED_DATA = "$BData\bench\dev"
$TempRun = Join-Path "$BData\tmp" ([guid]::NewGuid().ToString("N"))
& $BRunner -B -m pytest -q -ra -p pytest_asyncio.plugin --basetemp $TempRun -o "cache_dir=$BData\cache\pytest" "$BScripts\test_b_bc.py" "$BScripts\test_b_paired.py"
~~~

这组测试使用固定动作和缓存的开发镜像。单题冒烟检查也可以使用固定动作。输出写入 `runs\smoke`，不会混入付费结果。

~~~powershell
$Group = "smoke-" + [guid]::NewGuid().ToString("N")
& $BRunner -B "$BScripts\b_trial.py" $BData pydicom__pydicom-1694 BC-Guard $Group
~~~

## 4.2 的独立检索评测

重新加载工作树，输出到新目录。第一条 Python 命令只使用公开题面和原始版本的 Python 源码，生成定位结果。第二条命令才读取参考补丁，按参考修改文件及函数评分。函数级指标的分母只含能提取出原始函数目标的题目。文件命中、函数命中、修复成功分别统计。

~~~powershell
. .\bench\scripts\b-env.ps1
$Out = Join-Path "$BData\reports" ("retrieval-" + [guid]::NewGuid().ToString("N"))
& $BRunner -B "$BScripts\b42_audit.py" "$BData\bench\dev" $Out --workers 1
if ($LASTEXITCODE -eq 0) {
    & $BRunner -B "$BScripts\b42_audit.py" "$BData\bench\dev" $Out --score "$BData\bench\dev-1.parquet"
}
~~~

## 联合实验

- `b_trial.py` 只接收公开输入。推理容器与 C 保存补丁的容器隔离。B 的 4.6 仅用公开命令、原始检出和当前补丁做复查。公开检查通过也可能漏掉行为差异。
- `b_budget.py` 只在显式提供 `--paid` 和 `--key-file` 时用于收费推理。每步先按保守上界预留，再按返回的 usage 结算。无法确认是否计费的请求保留占款，避免自动重发。不要提交密钥、账本或运行轨迹。可用下面的命令只读查看本项目的累计费用。
- E0 至 E4 复现早期四题设置，关闭 B 的 4.6，最多 250 步和每题每组 0.60 美元。正式比较统一为 40 步、600 秒、每题每组 0.30 美元。两个设置分表报告。
- `b_protocol.py` 用公开 ID 和固定种子按仓库选题。`b_calibration.py` 首先确认原始版本失败而参考补丁通过，保留校验依据。`b_seal.py` 核对整组题号、问题摘要、基线提交、镜像、代码版本、调用次数、费用和预测文件哈希。已封存的结果不能静默替换。
- `b_grade.py` 在全新容器应用冻结的补丁，并使用 SWE-bench 的评测脚本和判分函数。空补丁和无法应用的补丁计入分母。基础环境错误须单列。`b_compare.py` 检查配对条件并输出 `paired.csv` 与 `summary.json`。开启事后定位统计时，记录首次在命令或输出出现目标路径、函数定义的轮次。该指标不能证明模型读懂了源码。

~~~powershell
. .\bench\scripts\b-env.ps1
& $BRunner -B -c "from b_budget import Ledger; from pathlib import Path; import sys; print(Ledger(Path(sys.argv[1])).summary())" "$BData\accounting"
~~~

账本只反映本工作区通过该客户端发出的请求。它无法读取账户余额或限制其他程序的费用。相同模型、种子和温度仍可能产生不同轨迹，已冻结的补丁是复核成绩的依据。
