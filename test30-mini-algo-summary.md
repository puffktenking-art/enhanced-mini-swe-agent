# Test30 Mini vs Algo 判分汇总

生成时间：2026-12-16T10:45:26  
口径：旧 Test20 + 新增 Test10，共 30 题；resolved 以 SWE-bench 官方报告 `*_ids` 为准，跨 A/B 与预算拆分 run 合并去重。费用为本地估算，不是 SophNet 真实账单。

## 总览

| 批次 | 题数 | Mini resolved | Algo resolved | Mini empty | Algo empty | Mini error/infra | Algo error/infra | Mini 估算 | Algo 估算 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 旧 Test20 | 20 | 11 | 10 | 5 | 4 | 0 | 0 | ¥3.597 | ¥6.124 |
| 新增 Test10 | 10 | 5 | 4 | 4 | 5 | 0 | 0 | ¥2.549 | ¥2.917 |
| **合计** | **30** | **16** | **14** | 9 | 9 | 0 | 0 | **¥6.147** | **¥9.041** |

## 配对变化

- 两臂都 resolved：**13**
- 仅 Mini resolved：**3**
- 仅 Algo resolved：**1**
- 两臂均未 resolved：**13**

平均每题估算：Mini ¥0.205，Algo ¥0.301；执行时长 Mini 78.9 min，Algo 97.6 min（不含判分等待）。

## 旧 Test20

| # | Instance | Mini 判分 | Mini 退出 | Mini 耗时 | Algo 判分 | Algo 退出 | Algo 耗时 | Mini 费用 | Algo 费用 |
|---:|---|---|---|---:|---|---|---:|---:|---:|
| 1 | `astropy__astropy-14182` | 空补丁 | RepeatedFormatError | 3.4min | ✅ resolved | Submitted | 4.0min | ¥0.255 | ¥0.406 |
| 2 | `astropy__astropy-14995` | ✅ resolved | Submitted | 78s | ✅ resolved | Submitted | 2.3min | ¥0.092 | ¥0.262 |
| 3 | `psf__requests-2674` | 空补丁 | RepeatedFormatError | 4.5min | 空补丁 | StepLimit | 5.1min | ¥0.446 | ¥0.607 |
| 4 | `psf__requests-863` | 未解决 | Submitted | 2.5min | 未解决 | Submitted | 77s | ¥0.210 | ¥0.079 |
| 5 | `pytest-dev__pytest-5221` | 空补丁 | RepeatedFormatError | 4.5min | 空补丁 | StepLimit | 4.4min | ¥0.232 | ¥0.439 |
| 6 | `pytest-dev__pytest-5413` | 未解决 | Submitted | 4.4min | 未解决 | StepLimit | 5.9min | ¥0.320 | ¥0.467 |
| 7 | `pytest-dev__pytest-5692` | ✅ resolved | Submitted | 66s | ✅ resolved | Submitted | 61s | ¥0.108 | ¥0.114 |
| 8 | `pytest-dev__pytest-7168` | ✅ resolved | Submitted | 66s | ✅ resolved | Submitted | 118s | ¥0.081 | ¥0.200 |
| 9 | `pytest-dev__pytest-7490` | ✅ resolved | Submitted | 3.2min | 未解决 | StepLimit | 4.6min | ¥0.319 | ¥0.457 |
| 10 | `pytest-dev__pytest-8906` | ✅ resolved | Submitted | 54s | ✅ resolved | Submitted | 4.4min | ¥0.052 | ¥0.281 |
| 1 | `astropy__astropy-14365` | ✅ resolved | Submitted | 74s | ✅ resolved | StepLimit | 2.1min | ¥0.105 | ¥0.245 |
| 2 | `psf__requests-2317` | 未解决 | Submitted | 104s | 未解决 | Submitted | 79s | ¥0.138 | ¥0.131 |
| 3 | `psf__requests-3362` | 未解决 | Submitted | 73s | 未解决 | Submitted | 2.5min | ¥0.109 | ¥0.150 |
| 4 | `pytest-dev__pytest-11148` | 空补丁 | RepeatedFormatError | 3.6min | 空补丁 | StepLimit | 4.6min | ¥0.235 | ¥0.386 |
| 5 | `pytest-dev__pytest-5227` | ✅ resolved | Submitted | 59s | ✅ resolved | Submitted | 3.6min | ¥0.096 | ¥0.329 |
| 6 | `pytest-dev__pytest-5495` | 空补丁 | RepeatedFormatError | 3.7min | 空补丁 | StepLimit | 5.3min | ¥0.272 | ¥0.434 |
| 7 | `pytest-dev__pytest-6116` | ✅ resolved | Submitted | 66s | ✅ resolved | StepLimit | 2.3min | ¥0.089 | ¥0.323 |
| 8 | `pytest-dev__pytest-7373` | ✅ resolved | Submitted | 73s | ✅ resolved | StepLimit | 118s | ¥0.077 | ¥0.225 |
| 9 | `pytest-dev__pytest-8365` | ✅ resolved | Submitted | 71s | 未解决 | Submitted | 3.6min | ¥0.078 | ¥0.331 |
| 10 | `pytest-dev__pytest-9359` | ✅ resolved | Submitted | 3.1min | ✅ resolved | Submitted | 3.0min | ¥0.285 | ¥0.258 |

## 新增 Test10

| # | Instance | Mini 判分 | Mini 退出 | Mini 耗时 | Algo 判分 | Algo 退出 | Algo 耗时 | Mini 费用 | Algo 费用 |
|---:|---|---|---|---:|---|---|---:|---:|---:|
| 1 | `django__django-11001` | ✅ resolved | Submitted | 109s | ✅ resolved | Submitted | 2.3min | ¥0.096 | ¥0.160 |
| 2 | `django__django-11564` | 空补丁 | RepeatedFormatError | 3.5min | 空补丁 | StepLimit | 9.2min | ¥0.275 | ¥0.639 |
| 3 | `sympy__sympy-13971` | ✅ resolved | Submitted | 26s | ✅ resolved | Submitted | 2.2min | ¥0.027 | ¥0.100 |
| 4 | `scikit-learn__scikit-learn-11281` | ✅ resolved | Submitted | 5.4min | ✅ resolved | StepLimit | 4.1min | ¥0.367 | ¥0.511 |
| 5 | `psf__requests-1963` | 未解决 | Submitted | 2.6min | 未解决 | Submitted | 108s | ¥0.187 | ¥0.172 |
| 1 | `django__django-11133` | ✅ resolved | Submitted | 79s | ✅ resolved | Submitted | 117s | ¥0.099 | ¥0.081 |
| 2 | `sympy__sympy-12419` | 空补丁 | RepeatedFormatError | 8.8min | 空补丁 | StepLimit | 3.8min | ¥0.582 | ¥0.425 |
| 3 | `matplotlib__matplotlib-23964` | ✅ resolved | Submitted | 63s | 空补丁 | EnvironmentError | 28s | ¥0.032 | ¥0.019 |
| 4 | `sphinx-doc__sphinx-7686` | 空补丁 | RepeatedFormatError | 4.1min | 空补丁 | ProviderResponseError | 2.5min | ¥0.446 | ¥0.282 |
| 5 | `pytest-dev__pytest-7220` | 空补丁 | RepeatedFormatError | 3.8min | 空补丁 | StepLimit | 4.1min | ¥0.439 | ¥0.526 |

## 有效 run

- 旧 Test20 mini: `20261216-083423-967556-mini`, `20261216-083443-643997-mini`
- 旧 Test20 algo: `20261216-090435-552395-full`, `20261216-085744-646192-full`
- 新增 Test10 mini: `20261216-095939-268915-mini`, `20261216-100029-545157-mini`
- 新增 Test10 algo: `20261216-101544-270435-full`, `20261216-102117-796837-full`, `20261216-102903-600765-full`, `20261216-103211-920517-full`

> 启动早期无 predictions 的失败目录未计入；它们没有可判分补丁。