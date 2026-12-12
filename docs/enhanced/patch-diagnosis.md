# 分工 C · 补丁、快照与诊断

分工 C 接收 A 的 Issue 和可见测试结果、B 在当前版本检索出的代码，返回候选补丁、可恢复的版本和带证据的诊断。B 决定下一步，并指定要恢复或导出的版本。A 在相应版本上执行测试。本地开发分支为 `feature/patch-diagnosis`，起点为 mini-SWE-agent 2.4.6 的 `04d809ceab9df28f9adaed044884180159172930`。

## 在原版 mini 中单独运行 C

`MemberCAgent` 保留 mini 的行动循环，由模型决定如何读代码、修改和提交。C 校验补丁、保存快照，并在修改后重跑已登记的检查。默认配置 B4 开启自动复测、结构化诊断和异常复现脚本过滤，关闭测试推荐。这里的 B4 是实验组名称，运行时不加载分工 A 或 B。

一段脚本可能专门确认旧错误能够触发。修复后它失败，未必说明代码出现了回归。C 会结合脚本结构和原始版本上的运行结果判断。可疑脚本在原始版本上通过时，C 保留输出供模型查看，避免把它当作必须保持的行为。在原始版本上失败的混合断言仍可用作复现证据。自动复测只能提供修复线索，最终成绩需另行评分。

### 开发题调用

在已安装项目及基准依赖的环境中，从仓库根目录运行。准备本机 Docker 开发镜像和只含公开字段的开发题，设置 `OPENAI_API_KEY`。下面的示例会调用付费模型，读取 `dev.jsonl` 的第一条记录和本地镜像清单 `images.json`。清单按题号索引，每项含镜像名 `name`、镜像 ID `digest` 与经校验的版本 `verified_commit`。

```python
import json
import subprocess
from pathlib import Path

from experiments.patch_diagnosis.mini_c_only import configuration, trial

row = json.loads(Path("dev.jsonl").read_text(encoding="utf-8-sig").splitlines()[0])
task = {k: row[k] for k in ("instance_id", "repo", "base_commit", "problem_statement")}
pin = json.loads(Path("images.json").read_text(encoding="utf-8-sig"))[task["instance_id"]]
digest = subprocess.check_output(
    ["docker", "image", "inspect", "--format", "{{.Id}}", pin["name"]], text=True
).strip()
if digest != pin["digest"] or task["base_commit"] != pin["verified_commit"]:
    raise ValueError("Development image or revision mismatch")
task["image_name"] = pin["name"]
result = trial(task, Path("runs/b4-seed7"), configuration(seed=7))
print(result["exit_status"], result["calls"])
```

两轮开发实验分别使用种子 7 和 17，模型为 `openai/gpt-5.4-mini-2026-03-17`，温度为 0，推理强度为 `none`。每题最多调用 250 次，累计估算费用达到 0.25 美元后停止发起新请求，每次最多输出 1536 个 token。请为不同配置和种子使用独立输出目录，`trial` 会复用目录内已完成的同题结果。开发实验使用经过校准的本地镜像。模型采样及环境差异可能影响结果。

`mini_c_only.py` 的批量命令行入口沿用已有的 100 题测试集清单，支持 `--seed` 和只校验输入的 `--prepare-only`。上面的 `trial` 接口可独立运行开发题。若要比较旧版 B4，在 `configuration` 中传入 `feedback=FeedbackOptions(filter_probes=False)`。`FeedbackOptions` 定义在 `minisweagent.enhanced.patch.mini_agent` 中。

### 本地验证

运行 `python -m pytest -q tests/enhanced`。若本机已有对应的 Marshmallow 开发镜像，可先设置环境变量 `MSWEA_HYBRID_DOCKER_TESTS=1`，同时运行容器集成测试。测试使用固定的模型回复。

## 复现一次回滚

在安装了本项目依赖的 Python 环境中，从仓库根目录执行以下命令。演示目录应使用新名称。

```bash
python -m pip install -e .
python experiments/patch_diagnosis/run.py demo ../a7-runs/c-demo-new
python -m pytest tests/enhanced -q
```

演示中的模型回复固定，Git 操作和 Python 测试实际执行。基线把空列表变成了 `None`。P1 修好空列表，却把 `None` 变成了空列表。A 的同一条测试从通过变成失败，C 据此记录回归。P2 保留两个输入。恢复 P1 时应再次看到 `test_missing` 失败，恢复 P2 后三条可见测试应全部通过。`demo.json` 保存五次测试的逐项结果，`events.jsonl` 保存候选和快照操作，`final.patch` 可以应用到最初的基线。

## A、B 接入方式

以下代码运行在宿主进程。传入原版的模型对象及本任务独占的 Docker 环境。未传 `env` 时，版本管理器在本机创建私有 Git 副本，适用于开发和单测。任务源码以指定源仓库已经提交的 HEAD 为准。

```python
from pathlib import Path
import yaml
from minisweagent.config import builtin_config_dir
from minisweagent.enhanced.adapters import Budget
from minisweagent.enhanced.contracts import IssueContext, RepoContext, TestResult
from minisweagent.enhanced.events import EventLog
from minisweagent.enhanced.orchestrator import PatchStages
from minisweagent.enhanced.patch.generator import PatchService
from minisweagent.enhanced.patch.planner import PatchConfig, retrieval_feedback
from minisweagent.enhanced.patch.validator import PatchPolicy
from minisweagent.enhanced.versioning.manager import VersionManager

events = EventLog(Path("runs") / task_id)
policy = PatchPolicy(allowed=("src/project/*",))
versions = VersionManager("/testbed", env=env, events=events, policy=policy)
config = PatchConfig(**yaml.safe_load((builtin_config_dir / "enhanced/patch.yaml").read_text()))
hooks = PatchStages(PatchService(versions, model, config), shared_task_budget)

issue = IssueContext(**issue_record)
context = RepoContext.from_dict(retrieval_record)  # B supplies versions.current().revision
candidate, snapshot = hooks.patch(issue, context, None, [])
# A executes visible tests in versions.cwd. B refreshes its snippets for snapshot.revision.
result = TestResult.from_execution(snapshot.revision, execution, statuses=after, before_status=before)
feedback = hooks.diagnose(result, refreshed_context, candidate.diff, [])
query = retrieval_feedback(feedback)
# B selects the target. A retests the restored revision.
restored = hooks.rollback(target_snapshot)
prediction = hooks.finalize(best_verified_snapshot)
```

| 交接位置 | 已实现的约定 |
| --- | --- |
| A → C | `stdout` 传截断前的原始输出，另传 `returncode`、`exception_info`、`errors`、`elapsed`。`statuses` 与 `before_status` 按完全相同的测试 ID 对齐。前测缺失时传空字典。 |
| B → C | `RepoContext` 包含 revision、片段的路径与行区间、符号和文本。可传 `graph_ref` 及当前小片段的 `neighbors`。生成前会核对 revision。 |
| C → B | `Diagnosis` 分开保存观察、断言、根因假设、未知项和建议。`query_spec` 给出失败测试、候选路径、符号及相邻符号。测试版本与检索版本不一致时，C 提示刷新。 |
| C → A | `SnapshotRef` 给出实际 Git revision、候选 ID、相对基线的文件状态和 diff 哈希。A 在 `versions.cwd` 下运行并记录该 revision。使用已 editable-install 的项目时，应让解释器优先导入该副本，例如设置 `PYTHONPATH=src`。 |
| B → 回滚与导出 | `restore(snapshot_id)` 验证私有副本的工作树并返回 `RestoreResult`。`export(base_revision, snapshot_id)` 导出所选快照的累计 diff，即使当前正在测试另一个分支也可导出。服务重启后可用 `VersionManager.resume(cwd, events=..., env=...)` 重连仍在运行的任务。 |

## 生成、校验和诊断

模型从 Issue、当前片段、上轮候选与失败证据生成计划、修改理由和编辑。生成器接受 unified diff，也能把唯一匹配的精确文本替换转换成 diff。第一轮生成一个候选。失败后可用 `propose_many` 从同一父版本生成备选，依次应用、运行共同测试并恢复父版本。静态校验检查可应用性，最终候选由 B 根据 A 的共同测试选择。

每个任务工作树只复制基线提交及其文件树。候选先在私有临时索引运行 `git apply --check --cached`，随后检查实际受影响的路径、文件数、增删行数、文件模式和修改后的 Python 语法。默认保护测试与评分路径。项目有专用评分目录时，任务创建方应把它加入保护名单，并按仓库实际源目录收紧 `allowed`。成功后才创建快照并切换工作树。版本冲突、外部改动或语法错误会保留原始错误。基线之外的历史提交不会进入任务副本。

诊断器识别 pytest、unittest、Python 堆栈、断言、退出码及环境故障。对同一测试，基线 PASS 且候选 FAIL 才报告新增回归。缺少可比较前测时保留 `unknown`。根因候选按堆栈、diff 和片段交集定位，可带入 B 的邻居符号。默认采用规则推断。启用模型推断时，模型必须引用已观察的帧或已检索到的文件行号，无法核对的引用会退回规则结果。

## 开关与预算

| 配置 | 作用 |
| --- | --- |
| `patch_plan: false` | 使用基础生成提示，保留同一套补丁校验和版本管理。 |
| `structured_diagnosis: false` | B 和 C 接收原始测试日志。 |
| `model_hypothesis: true` | 允许额外一次模型根因推断，消耗同一任务预算。默认关闭。 |
| `max_candidates`、`feedback_chars` | 分别限制每轮备选数及传给模型的反馈长度。完整日志按内容哈希留存。 |

A、B、C 可以复用 `MeteredModel` 与同一个 `Budget(max_calls=..., max_cost=...)`。调用前检查余额，调用后写入实际用量。最后一次调用可能超过软费用上限。返回格式错误也占用次数并记录已知费用。没有可用价格时记录未知，启用费用上限时暂停后续调用。

成对实验将框架重试次数设为 1，SDK 自动重试设为 0。Token 和金额取模型适配器实际返回的记录。本地模型的直接 API 费用为零，耗时另记。

## 实验入口

构造开发集含 8 个固定任务，每项从同一份有缺陷的初稿开始。每个配置获得一次后续生成机会。真实模型通过原版 LiteLLM 适配器调用本机 Ollama。每次测试启动无网络容器，宿主密钥和项目目录均不挂载进去。运行器可在相同清单下续跑，清单、逐题预测、原始输出和指标保存在输出目录。

```bash
python experiments/patch_diagnosis/run.py ablate ../a7-runs/c-dev-new
python experiments/patch_diagnosis/sqlfluff_pilot.py .. ../a7-runs/c-sqlfluff-new
python experiments/patch_diagnosis/score_sqlfluff.py ../a7-runs/c-sqlfluff-new
```

第一条命令需要本机 `llama3:8b` 和已载入的 SQLFluff 评测镜像。第二条读取工作区已有的公开 Issue 轨迹和模型初稿，也可从交付包的脱敏输入复现。第三条使用安装 SWE-bench 4.1.0 的 Linux 环境及缓存的 `princeton-nlp/SWE-bench_Lite` dev split。评分输出在单独的 `official/` 目录；生成器只读取公开复现、检索片段和候选历史。

审计脚本复核初稿重放。补救实验对符合条件的开发任务追加一次本地推理。其余两条命令从已保存的结果生成海报插图和离线看板，绘图使用 Matplotlib。

```bash
python experiments/patch_diagnosis/audit.py ../a7-runs/c-dev-new
python experiments/patch_diagnosis/recover.py ../a7-runs/c-dev-new ../a7-runs/c-recovery-new
python experiments/patch_diagnosis/figure.py ../a7-runs/c-dev-new ../a7-runs/c-demo-new/demo.json docs/enhanced/patch-outcomes.png --recovery ../a7-runs/c-recovery-new/summary.json
python experiments/patch_diagnosis/dashboard.py ../a7-runs/c-dev-new ../a7-runs/c-demo-new ../a7-runs/c-sqlfluff-new/official dashboard/patch-diagnosis.html --recovery ../a7-runs/c-recovery-new/summary.json
```

补救策略由 B 显式触发。原候选被拒后调用 `hooks.retry_rejected(issue, context, target_snippet, feedback, rejection)`。目标片段从 Python 声明或装饰器开始，包含完整函数或类。服务在当前 revision 核对行区间和原文，只允许改写该定义并保留其名称及函数参数。它与首次生成使用同一 `Budget`。补救实验为每个符合条件的任务预留了一次额外调用，结果独立于一次调用的三组消融。

严格复现已归档实验时使用报告中注明的冻结提交、模型摘要和镜像摘要。当前版本可以在新的输出目录运行。已有清单和当前源码不一致时，续跑会停止，以免混入不同版本的结果。
