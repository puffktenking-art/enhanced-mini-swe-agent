# Enhanced mini-SWE-agent · 终版 `B-Trace-Adaptive-NoFeedback`

> **CSC5051 / CSC6052 / MDS5110 NLP Final Project (Track A7)**
> 基于 [`mini-swe-agent`](docs/upstream-README.md) 构建的仓库级代码修复智能体：在保留原生 Bash 线性极简主循环的前提下，结合 **AST + BM25 + 图依赖检索定位（B4.2）** 与 **源码 Diff 指纹驱动的自适应输出压缩与节拍控制（`B-Trace-Adaptive-NoFeedback`）**，在 **SWE-bench Lite 全量 300 题** 上实现与 `SWE-agent` / `mini-SWE-agent` 持平略高的解决率（**70.67%**），同时将总 Token 消耗降低 **57.84%**（vs `SWE-agent`）和 **29.95%**（vs `mini-SWE-agent`）。

---

## 1. 终版核心入口与工作机制

- **终版配置名称**：`B-Trace-Adaptive-NoFeedback`
- **核心代码位置**：
  - [`src/minisweagent/enhanced/repair/adaptive.py`](src/minisweagent/enhanced/repair/adaptive.py)：`AdaptiveTraceAgent` / `AdaptiveWithoutFeedback`（`progress_feedback = False`）
  - [`src/minisweagent/enhanced/guidance.py`](src/minisweagent/enhanced/guidance.py) & [`src/minisweagent/enhanced/repository/v4/trace.py`](src/minisweagent/enhanced/repository/v4/trace.py)：开局 `V6-Trace` 代码位置与关联测试提示注入、`FollowUp` 多跳补充锚点
  - [`bench/scripts/b_trial.py`](bench/scripts/b_trial.py) & [`bench/scripts/run_muse.py`](bench/scripts/run_muse.py)：四组/消融受控对比与隔离容器评测入口
- **设计要点**：
  1. **开局精准导航（零额外模型调用）**：基于当前 `base_commit` 构造 AST 符号索引、BM25 与文件 import 图，注入 Top-K 函数片段、调用链与关联 `test_*` 测试节点提示（`regression_hint`），并在读文件后按需补充 `FollowUp` 锚点。
  2. **源码 Diff 指纹状态感知（`SNAPSHOT`）**：每轮动作后在隔离容器内对 `git diff HEAD` 计算 SHA-256，用于跟踪真实源码改动阶段，零成本替代重型独立评审调用。
  3. **连续重复输出折叠（`b46_masked`）**：同一源码修订版下连续出现相同长输出（>700 字符）时，在模型上下文中折叠为精简引用，同时在本地审计轨迹保留原始输出；终版 `NoFeedback` 进一步关闭了额外的运行时文字催促反馈（`progress_feedback = False`），经 100 题消融证实兼顾最高解决率与最低成本。

---

## 2. 仓库开发演进与分支 / 里程碑导览

为清晰呈现从三人分工探索、重构减法到终版定型的完整过程，仓库保留了以下关键里程碑 Tag 与归档分支（可在 GitHub **Tags / Releases** 查看）：

| 阶段 | 里程碑 Tag / 分支 | 核心工作内容 |
| --- | --- | --- |
| **阶段 1：模块化研发与 ABC 联调** | `milestone-1-v1-light` · `milestone-2-abc-integration`<br>`milestone-3-member-a-final` · `milestone-4-patch-diagnosis` | 分别实现 A（题面分析与测试选择）、B（AST/BM25/图检索与修复控制）、C（补丁规划、快照恢复与错误诊断），完成三人集成与 Test 20 配对验证（文档见 [`docs/team/`](docs/team/abc-collab-zh.md)）。 |
| **阶段 2：极简化重构与泛化审计** | `milestone-5-a7-lite` · 分支 [`archive/a7-lite`](https://github.com/puffktenking-art/enhanced-mini-swe-agent/tree/archive/a7-lite)<br>日志分支 [`results/tri100-deepseek-20261215`](https://github.com/puffktenking-art/enhanced-mini-swe-agent/tree/results/tri100-deepseek-20261215) | 针对重型工作流跨题泛化与高开销问题做减法，独立重构出 `A7-Lite`（`Algo + L1` 缓存 + `adaptive_verify`），并完成 100 题 DeepSeek 三组受控对比与日志脱敏归档。 |
| **阶段 3：回归原生主循环叠加 B-Trace** | `milestone-6-b-trace-adaptive` | 将 B4.2 检索定位与轻量 `Pace` 状态机直接嫁接到 `mini-swe-agent` 原生 Bash 循环，保留自由终端调试能力，解决受限工具环境下的性能瓶颈。 |
| **阶段 4：消融定型与 300 题验证（终版）** | **`v1.0-final-nofeedback`** · 默认主分支 **`main`** | 定型终版 **`B-Trace-Adaptive-NoFeedback`**，在 `Muse Ember 1.1` 上完成 **SWE-bench Lite 全量 300 题三系统对比** 与 **100 题四组消融实验**。 |

---

## 3. 实验结果速览（模型：`Muse Ember 1.1`）

### 全量 300 题三系统受控对比
| 系统 | 解出 / 总题数 | 解决率 | 模型调用数 | 总 Token | 参考费用（USD） | 空补丁 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `SWE-agent`（上游默认） | `211 / 300` | `70.33%` | `10,682` | `266.49M` | `$2.2874` | `2` |
| `mini-SWE-agent`（原生基线） | `210 / 300` | `70.00%` | `8,121` | `160.40M` | `$1.7716` | `0` |
| **`B-Trace-Adaptive-NoFeedback`（终版）** | **`212 / 300`** | **`70.67%`** | **`6,545`** | **`112.35M`** | **`$1.4089`** | **`0`** |

### 100 题四组消融实验
| 消融版本 | 解出 | 解决率 | 模型调用数 | 总 Token | 参考费用（USD） |
| --- | ---: | ---: | ---: | ---: | ---: |
| `mini` | `68 / 100` | `68.0%` | `2,747` | `55.57M` | `$0.6012` |
| `B-Trace-NoFeedback`（仅定位） | `67 / 100` | `67.0%` | `2,642` | `51.00M` | `$0.5533` |
| `mini-Adaptive-NoFeedback`（仅自适应） | `67 / 100` | `67.0%` | `2,353` | `41.58M` | `$0.5002` |
| **`B-Trace-Adaptive-NoFeedback`（终版）** | **`69 / 100`** | **`69.0%`** | **`2,247`** | **`39.23M`** | **`$0.4801`** |

详细数据、McNemar 检验与交互式离线看板说明请查看：[`docs/FINAL_RESULTS_ZH.md`](docs/FINAL_RESULTS_ZH.md)（完整交互式离线看板压缩包 `a7-dashboard-final-ablation.zip` 随 Release `v1.0-final-nofeedback` 提供）。

---

## 4. 仓库目录结构

```text
├── src/minisweagent/
│   ├── agents/                  # 原版 mini-SWE-agent 核心循环
│   └── enhanced/                # 本项目原创增强模块
│       ├── repository/          # B4.2 AST/BM25/import 图索引与 V4/V6 导航
│       ├── repair/              # adaptive.py (B-Trace-Adaptive / NoFeedback)、progress.py、trace_v2.py 等
│       ├── issue/ & diagnosis/  # 题面解析与错误诊断组件
│       └── guidance.py          # 检索引导与 FollowUp 接入基类
├── bench/scripts/               # 受控评测与看板生成脚本（run_muse.py, b_trial.py, b_dashboard.py 等）
├── tests/enhanced/              # 增强模块离线单元测试
├── docs/
│   ├── FINAL_RESULTS_ZH.md      # 终版 300 题 + 100 题消融结果汇总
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
PYTHONPATH="src:bench/scripts" pytest -q tests/enhanced/test_adaptive_trace.py tests/enhanced/test_trace_v2.py tests/enhanced/test_trace_reset.py bench/scripts/test_b_budget.py
```

### 运行终版单题冒烟 / 受控评测

详细环境依赖、镜像准备与分片参数请参见 [`docs/MUSE_TESTING_ZH.md`](docs/MUSE_TESTING_ZH.md)：

```powershell
$env:PYTHONPATH = "$PWD\src;$PWD\bench\scripts"
# 离线冒烟验证（不消耗 API）
python bench/scripts/run_muse.py --arm B-Trace-Adaptive-NoFeedback --start 1 --count 1 --output "$HOME\muse-benchmark"
```

---

*原版 `mini-swe-agent` 使用说明与引用信息保留于 [`docs/upstream-README.md`](docs/upstream-README.md)。*
