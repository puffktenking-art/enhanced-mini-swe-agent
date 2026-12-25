# TraceGuide · Enhanced `mini-SWE-agent` (`B-Trace-Adaptive-NoFeedback`)

> **CSC5051 / CSC6052 / MDS5110 NLP Final Project (Track A7: A Repository-Repair Agent on Real Issues)**
> **System / Method Name in Report**: **`TraceGuide`** *(code configuration / CLI `--arm`: `B-Trace-Adaptive-NoFeedback`)*

**Research Question & Headline Result**: Under matched per-issue budgets on a fixed backbone (`Muse Ember 1.1`, `temp=0`, `250` steps, `600s`, `$0.30/issue`), can lightweight repository structural retrieval (**AST + BM25 + import graph**, `B-Trace`) combined with efficiency-oriented execution guidance and candidate test hints (**`Adaptive-NoFeedback`**)—while preserving native Bash execution feedback—reduce model calls and token cost without sacrificing solve rate?
- **SWE-bench Lite (300 tasks)**: **`TraceGuide`** solves **`212 / 300` (`70.67%`, `0` empty patches)** vs. `mini-SWE-agent` (`210 / 300`, `70.00%`) and `SWE-agent` (`211 / 300`, `70.33%`), reducing total tokens by **`29.95%`** vs. `mini` (`160.40M → 112.35M`) and **`57.84%`** vs. `SWE-agent` (`266.49M → 112.35M`), and reducing reference cost to **`$1.4089`** (`$0.00665` per solved issue).
- **SWE-bench Verified (500 tasks, 4-arm matched comparison)**: **`TraceGuide`** solves **`398 / 500` (`79.6%`)** at **`$2.3374`** (`-19.9%` cost vs. `mini` `402/500`, `$2.9183`; `+1.0 pp` & `-38.1%` cost vs. `SWE-agent` `393/500`, `$3.7769`), while disabling test execution (`mini-direct-submit`, `test_policy.py`) drops `mini` by `-22` solved issues (`380 / 500`, `76.0%`).

基于 [`mini-swe-agent`](docs/upstream-README.md) 构建的仓库级代码修复智能体 **`TraceGuide`**（仓库内受控评测参数名 `B-Trace-Adaptive-NoFeedback`）：保留原生 Bash 线性主循环与完整终端执行反馈，结合 **AST + BM25 + import 图检索定位（`B-Trace`）** 与 **高效执行行为建议 + 关联测试节点引导（`Adaptive-NoFeedback`）**，在统一模型 **`Muse Ember 1.1`** 下完成 **SWE-bench Lite（300 题三系统对比 + 100 题四组消融）** 与 **SWE-bench Verified（500 题四组对比）**。

---

## 1. 终版核心入口与机制设计

- **报告命名 / 代码配置映射**：**`TraceGuide`** = `B-Trace-Adaptive-NoFeedback`（为保持与全量轨迹及评测脚本完全一致，命令行 `--arm` 与原始 CSV 表中沿用 `B-Trace-Adaptive-NoFeedback`）。
- **核心代码位置**：
  - [`src/minisweagent/enhanced/repair/adaptive.py`](src/minisweagent/enhanced/repair/adaptive.py)：`AdaptiveTraceAgent` / `AdaptiveWithoutFeedback`（`progress_feedback = False`）
  - [`src/minisweagent/enhanced/guidance.py`](src/minisweagent/enhanced/guidance.py) & [`src/minisweagent/enhanced/repository/v4/trace.py`](src/minisweagent/enhanced/repository/v4/trace.py)：开局检索符号与关联测试节点提示注入、`FollowUp` 多跳补充锚点
  - [`bench/scripts/run_muse.py`](bench/scripts/run_muse.py)、[`bench/scripts/b_trial.py`](bench/scripts/b_trial.py) & [`bench/scripts/test_policy.py`](bench/scripts/test_policy.py)：多组受控对比、离线冒烟测试及 `DirectSubmitAgent`（`mini-direct-submit`）无执行反馈基线
- **设计要点**：
  1. **开局精准定位与候选测试引导（零额外模型调用）**：基于目标 `base_commit` 构建 AST 符号索引、BM25 与 import 依赖图，将 Top-K 源码位置与最多 2 个相关公开 `pytest` 节点提示注入开局上下文，读文件后按需触发 `FollowUp` 补充锚点。
  2. **高效作业系统建议与节制上下文（`Adaptive-NoFeedback`）**：通过开局系统提示引导模型合并相关读取、控制冗余输出并聚焦邻近回归验证，同时关闭额外的运行期动态催促文本（`progress_feedback = False`），由实验轨迹核查确认主要节省源于开局行为建议与候选测试引导（代码内建的同 diff 重复长输出折叠 `b46_masked` 在本次公开基准运行中触发为 `0`）。
  3. **保留原生执行反馈（Verified 直接提交对照）**：在 Verified 500 题四组对比中新增禁止测试执行、修改后直接提交的 `mini-direct-submit` 基线，以 `+22` 题解决数差额实证执行环境反馈的价值。

---

## 2. 仓库开发演进与分支 / 里程碑导览

为清晰呈现从三人分工探索、重构减法到终版 **`TraceGuide`** 定型的完整历程，仓库保留以下关键里程碑 Tag 与归档分支（可在 GitHub **Tags / Releases** 查看）：

| 阶段 | 里程碑 Tag / 分支 | 核心工作内容 |
| --- | --- | --- |
| **阶段 1：模块化研发与 ABC 联调** | `milestone-1-v1-light` · `milestone-2-abc-integration`<br>`milestone-3-member-a-final` · `milestone-4-patch-diagnosis` | 分别实现 A（题面分析与测试选择）、B（AST/BM25/图检索与修复控制）、C（补丁规划、快照恢复与错误诊断），完成三人集成与 Test 20 配对验证（详见 [`docs/team/`](docs/team/abc-collab-zh.md)）。 |
| **阶段 2：极简化重构与泛化审计** | `milestone-5-a7-lite` · 分支 [`archive/a7-lite`](https://github.com/puffktenking-art/enhanced-mini-swe-agent/tree/archive/a7-lite)<br>日志分支 [`results/tri100-deepseek-20261215`](https://github.com/puffktenking-art/enhanced-mini-swe-agent/tree/results/tri100-deepseek-20261215) | 针对重型工作流跨题泛化与高开销问题做减法，独立重构出 `A7-Lite`（`Algo + L1` 缓存 + `adaptive_verify`），并完成 100 题 DeepSeek 三组受控对比与日志脱敏归档。 |
| **阶段 3：回归原生主循环叠加 B-Trace** | `milestone-6-b-trace-adaptive` | 将 B4.2 检索定位与轻量状态跟踪直接嫁接到 `mini-swe-agent` 原生 Bash 循环，保留自由终端调试能力。 |
| **阶段 4：全量验证、直接提交对照与定型（终版 `TraceGuide`）** | **`v1.0-final-nofeedback`** · 默认主分支 **`main`** | 定型终版 **`TraceGuide`**（`B-Trace-Adaptive-NoFeedback`），合入 `DirectSubmitAgent`（`test_policy.py`）与 `--roster`（`run_muse.py`），在 `Muse Ember 1.1` 上完成 **Lite 300 题**、**Lite 100 题消融** 与 **Verified 500 题四组对照**。 |

---

## 3. 实验结果速览（模型：`Muse Ember 1.1`）

### 实验 1：SWE-bench Verified 全量 500 题四组对照（含无测试反馈对比）
| 系统 | 解出 / 总题数 | 解决率 | 模型调用数 | 参考费用（USD） |
| --- | ---: | ---: | ---: | ---: |
| `SWE-agent`（上游默认） | `393 / 500` | `78.6%` | `17,482` | `$3.7769` |
| `mini-SWE-agent`（原生基线） | `402 / 500` | `80.4%` | `13,507` | `$2.9183` |
| **`TraceGuide`（`B-Trace-Adaptive-NoFeedback`）** | **`398 / 500`** | **`79.6%`** | **`10,976`** | **`$2.3374`** |
| `mini-direct-submit`（禁止执行测试对照） | `380 / 500` | `76.0%` | `9,749` | `$2.2821` |

### 实验 2：SWE-bench Lite 全量 300 题三系统受控对比
| 系统 | 解出 / 总题数 | 解决率 | 模型调用数 | 总 Token | 参考费用（USD） | 空补丁 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `SWE-agent`（上游默认） | `211 / 300` | `70.33%` | `10,682` | `266.49M` | `$2.2874` | `2` |
| `mini-SWE-agent`（原生基线） | `210 / 300` | `70.00%` | `8,121` | `160.40M` | `$1.7716` | `0` |
| **`TraceGuide`（`B-Trace-Adaptive-NoFeedback`）** | **`212 / 300`** | **`70.67%`** | **`6,545`** | **`112.35M`** | **`$1.4089`** | **`0`** |

### 实验 3：Lite 100 题四组消融实验
| 消融版本 | 解出 | 解决率 | 模型调用数 | 总 Token | 参考费用（USD） |
| --- | ---: | ---: | ---: | ---: | ---: |
| `mini` | `68 / 100` | `68.0%` | `2,747` | `55.57M` | `$0.6012` |
| `B-Trace-NoFeedback`（仅定位） | `67 / 100` | `67.0%` | `2,642` | `51.00M` | `$0.5533` |
| `mini-Adaptive-NoFeedback`（仅自适应） | `67 / 100` | `67.0%` | `2,353` | `41.58M` | `$0.5002` |
| **`TraceGuide`（`B-Trace-Adaptive-NoFeedback`）** | **`69 / 100`** | **`69.0%`** | **`2,247`** | **`39.23M`** | **`$0.4801`** |

完整数值说明、离线复评细节与轨迹归因分析请查看：[`docs/FINAL_RESULTS_ZH.md`](docs/FINAL_RESULTS_ZH.md)（CSV 汇总表位于 [`docs/results/`](docs/results/Verified-Muse-汇总.csv)；完整轨迹包与离线交互看板随 GitHub Release [`v1.0-final-nofeedback`](https://github.com/puffktenking-art/enhanced-mini-swe-agent/releases/tag/v1.0-final-nofeedback) 提供）。

---

## 4. 仓库目录结构

```text
├── src/minisweagent/
│   ├── agents/                  # 原版 mini-SWE-agent 核心循环
│   └── enhanced/                # TraceGuide 原创增强模块
│       ├── repository/          # B4.2 AST/BM25/import 图索引与 V4/V6 导航
│       ├── repair/              # adaptive.py (TraceGuide / B-Trace-Adaptive-NoFeedback)、progress.py、trace_v2.py 等
│       ├── issue/ & diagnosis/  # 题面解析与错误诊断组件
│       └── guidance.py          # 检索引导与 FollowUp 接入基类
├── bench/scripts/               # 受控评测与看板生成脚本（run_muse.py, test_policy.py, b_trial.py, b_dashboard.py 等）
├── tests/enhanced/              # 增强模块离线单元测试
├── docs/
│   ├── FINAL_RESULTS_ZH.md      # 终版 Verified 500 + Lite 300 + Lite 100 消融全量结果汇总
│   ├── results/                 # 正式统计汇总 CSV（Verified-Muse-汇总 / Lite-Muse-300 / Lite-Muse-100-ablation）
│   ├── MUSE_TESTING_ZH.md       # Muse 四组受控复现说明
│   ├── B_TRACE_V2_ZH.md         # B-Trace V2 / Reset 实验说明
│   ├── upstream-README.md       # 原版 mini-SWE-agent README 存档
│   └── team/                    # 团队各阶段模块说明与脱敏轨迹样本
└── experiments/                 # 阶段性离线诊断与实验脚本
```

---

## 5. 快速验证与复现

### 运行核心离线单元测试（无需 API 密钥）

```bash
PYTHONPATH="src:bench/scripts" pytest -q tests/enhanced/test_adaptive_trace.py tests/enhanced/test_trace_v2.py tests/enhanced/test_trace_reset.py tests/enhanced/test_repair_agent.py bench/scripts/test_b_budget.py
```

### 运行 `TraceGuide` 单题冒烟 / 受控评测

详细环境依赖、镜像准备与分片参数请参见 [`docs/MUSE_TESTING_ZH.md`](docs/MUSE_TESTING_ZH.md)：

```powershell
$env:PYTHONPATH = "$PWD\src;$PWD\bench\scripts"
# 离线冒烟验证（不消耗 API）
python bench/scripts/run_muse.py --arm B-Trace-Adaptive-NoFeedback --start 1 --count 1 --output "$HOME\muse-benchmark"
```

---

*原版 `mini-swe-agent` 使用说明与引用信息保留于 [`docs/upstream-README.md`](docs/upstream-README.md)。*
