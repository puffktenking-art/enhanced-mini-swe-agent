# Muse 1.3 四组测试说明

在仓库根目录操作。四组共用 SWE-bench Lite 的 100 个固定测试实例，每题各跑一次。题号以 `bench/scripts/muse_test100.json` 的顺序为准，1 到 100。清单仅包含题目 ID、仓库、基准提交和题面校验值。这批题已用于探索性实验。

| --arm | 行为 |
| --- | --- |
| mini | 原生 DefaultAgent 和 SWE-bench 提示词 |
| B-Trace | 增加代码定位和跟进提示 |
| B-Trace-Adaptive | 增加进度与预算提醒、重复输出处理、关联测试建议 |
| SWE-agent | 上游默认工具和提交复查 |
| all | 按题依次跑上述四组，合计 400 个任务 |

## 环境

建议 Python 3.12、Git、Docker Linux 容器和足够的镜像存储。下面给出 PowerShell 命令。结果放在仓库外。先按需下载少数镜像，避免一次占满磁盘。

```powershell
git switch feature/b-trace-adaptive
python -m venv .venv
$py = "$PWD\.venv\Scripts\python.exe"
& $py -m pip install -e ".[dev]" tiktoken datasets httpx
$env:PYTHONPATH = "$PWD\src;$PWD\bench\scripts"
$env:PYTHONUTF8 = "1"
$env:LITELLM_LOCAL_MODEL_COST_MAP = "True"
$out = Join-Path $HOME 'muse-benchmark'
& $py -m pytest -q tests/enhanced/test_adaptive_trace.py bench/scripts/test_b_budget.py
& $py bench/scripts/run_muse.py --arm B-Trace-Adaptive --start 1 --count 1 --pull --output $out
```

默认使用脚本动作验证流程，不调用模型。首次需要联网下载数据集、分词器及指定镜像。已有镜像时去掉 `--pull`。已有公开题面 JSONL 时可加 `--source 路径`，每行需要 instance_id、repo、base_commit、problem_statement。脚本按清单校验题面。Docker 容器在生成时断网。

## SWE-agent 额外依赖

仅在运行 SWE-agent 或 all 时需要。建议单独虚拟环境，按上面的步骤装项目依赖，再从下列仓库固定提交安装上游依赖，保留 Git 目录供版本检查。

```powershell
git clone https://github.com/SWE-agent/SWE-agent.git ../SWE-agent
git -C ../SWE-agent checkout 3ea751c087f32b16e039a2233dd6eefecef325d5
& $py -m pip install -e ../SWE-agent
& $py bench/scripts/run_muse.py --arm SWE-agent --start 1 --count 1 --output $out
```

适配器从 `$out/smoke/wheels/swe-tools` 或 `$out/live/wheels/swe-tools` 读取离线 tree_sitter 和 tree_sitter_languages Linux x86_64 wheels。按容器 Python ABI 准备，参考版本分别是 0.21.3 和 1.10.2。缺失时文件映射功能可能不可用。上游安装遇到平台依赖问题可使用 WSL2。

## 正式生成

仅在明确传入 `--live` 后使用 OpenCode Go。请使用自己的订阅，密钥只放在当前终端的环境变量中。不要上传密钥、轨迹或数据目录。若团队分片，每人指定不同的 start 和 count。下面的首条命令只跑 1 题的四组，第二条从同一目录继续到 100 题。只测单组可把 all 换成表格中对应名称。

```powershell
$env:OPENCODE_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'OpenCode Go key' -AsSecureString)).Password
& $py bench/scripts/run_muse.py --arm all --start 1 --count 1 --live --output $out
& $py bench/scripts/run_muse.py --arm all --start 1 --count 100 --pull --live --output $out
Remove-Item Env:OPENCODE_API_KEY
```

模型固定为 muse-spark-1.3-contributor，Responses API，medium 思考，自动选择工具，温度 0。单次输出最多 8192 tokens，每题每组 250 次、600 秒、0.30 美元估算上限。估价采用每百万 token 未命中输入 0.10、缓存输入 0.002、输出 0.20 美元，订阅用量以平台为准。服务地区和可用额度依账号而定。不会回退到其他模型。

碰到额度异常、接口错误或连接故障时停止。查看 live 下的 pause、quota.stop 和每题回执。额度耗尽时请等恢复，确认可继续后将停止标记移到备份目录，再执行原命令。保留已有 result.json 的任务。中断且没有 result.json 的题先整体移出结果目录保存，避免混用两次回执。每个输出目录只对应一个配置且只允许一个进程写入。更改模型或预算后换目录。

## 评分和交付

生成和评分分开。使用 Linux 或 WSL2 的独立环境安装 swebench==4.1.0，在能访问 Docker 的终端执行。替换预测文件的绝对路径，按组更换文件和 run_id。

```bash
python -m swebench.harness.run_evaluation --dataset_name princeton-nlp/SWE-bench_Lite --split test --predictions_path /path/to/muse-benchmark/live/mini.json --max_workers 3 --run_id muse_mini_100
```

提交给队友的材料包括各组预测 JSON、官方评分报告、Git 提交号和调用用量汇总。空补丁按未解决计，评测环境报错单列，确保每组都有相同 100 个 ID 后再比较。不要把生成阶段的 Submitted 当成解决。无费用演练输出在 smoke 中，不能用于正式评分。

本分支提供可移植的串行入口，复用仓库 b_runtime 的隔离工作区。原实验使用本机预处理的源码包、个别离线 pytest 依赖和并行调度，未随仓库分发。请记录 Docker 镜像 ID 和实际依赖差异。旧的 b_trial.py 单独运行有不同默认值，复现实验请用 run_muse.py。
