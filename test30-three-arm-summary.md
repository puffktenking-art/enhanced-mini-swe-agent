# 历史 Test30 三臂结果与本地成本

生成时间：2026-12-16T12:10:17

> 注意：Mini/标准 Algo 是修复前旧跑批；Algo+L1 也可能包含修复落盘前后的混合配置。以下用于历史对照，严格控制变量结果等待 `ctrl30-mini/algo/l1` 重跑。

| 臂 | resolved | unresolved | empty | error | infra | 本地估算费用 | 题均费用 | tokens | agent执行时长合计 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Mini | 16 | 5 | 9 | 0 | 0 | ¥6.147 | ¥0.205 | 10,961,405 | 78.9 min |
| 标准 Algo | 14 | 7 | 9 | 0 | 0 | ¥9.041 | ¥0.301 | 17,806,102 | 97.6 min |
| Algo+L1 | 17 | 7 | 6 | 0 | 0 | ¥7.445 | ¥0.248 | 12,892,144.0 | 127.3 min |

L1 分段峰值预留金额（含失败请求高成本预留口径）：¥7.801；实际已知调用估算为 ¥7.445。

## Resolved 集合重叠

- 三臂都 resolved：**13**
- 仅 Mini：1；仅标准 Algo：0；仅 Algo+L1：1
- Mini+Algo 但 L1 未 resolved：0
- Mini+L1 但 Algo 未 resolved：2
- Algo+L1 但 Mini 未 resolved：1
- 三臂均未 resolved：12

## 旧20/新增10拆分

| 子集 | Mini resolved/费用 | Algo resolved/费用 | Algo+L1 resolved/费用 |
|---|---:|---:|---:|
| 旧 Test20（20题） | 11 / ¥3.597 | 10 / ¥6.124 | 11 / ¥4.764 |
| 新增 Test10（10题） | 5 / ¥2.549 | 4 / ¥2.917 | 6 / ¥2.681 |

## 逐题状态与费用

| # | 题目 | Mini | Mini费用 | Algo | Algo费用 | Algo+L1 | L1费用 |
|---|---|---|---|---|---|---|---|
| 1 | `astropy__astropy-14182` | empty | ¥0.255 | resolved | ¥0.406 | resolved | ¥0.283 |
| 2 | `astropy__astropy-14995` | resolved | ¥0.092 | resolved | ¥0.262 | resolved | ¥0.096 |
| 3 | `psf__requests-2674` | empty | ¥0.446 | empty | ¥0.607 | unresolved | ¥0.490 |
| 4 | `psf__requests-863` | unresolved | ¥0.210 | unresolved | ¥0.079 | empty | ¥0.014 |
| 5 | `pytest-dev__pytest-5221` | empty | ¥0.232 | empty | ¥0.439 | unresolved | ¥0.459 |
| 6 | `pytest-dev__pytest-5413` | unresolved | ¥0.320 | unresolved | ¥0.467 | empty | ¥0.453 |
| 7 | `pytest-dev__pytest-5692` | resolved | ¥0.108 | resolved | ¥0.114 | resolved | ¥0.070 |
| 8 | `pytest-dev__pytest-7168` | resolved | ¥0.081 | resolved | ¥0.200 | resolved | ¥0.144 |
| 9 | `pytest-dev__pytest-7490` | resolved | ¥0.319 | unresolved | ¥0.457 | resolved | ¥0.446 |
| 10 | `pytest-dev__pytest-8906` | resolved | ¥0.052 | resolved | ¥0.281 | resolved | ¥0.107 |
| 11 | `astropy__astropy-14365` | resolved | ¥0.105 | resolved | ¥0.245 | resolved | ¥0.148 |
| 12 | `psf__requests-2317` | unresolved | ¥0.138 | unresolved | ¥0.131 | unresolved | ¥0.140 |
| 13 | `psf__requests-3362` | unresolved | ¥0.109 | unresolved | ¥0.150 | unresolved | ¥0.099 |
| 14 | `pytest-dev__pytest-11148` | empty | ¥0.235 | empty | ¥0.386 | empty | ¥0.594 |
| 15 | `pytest-dev__pytest-5227` | resolved | ¥0.096 | resolved | ¥0.329 | resolved | ¥0.279 |
| 16 | `pytest-dev__pytest-5495` | empty | ¥0.272 | empty | ¥0.434 | unresolved | ¥0.474 |
| 17 | `pytest-dev__pytest-6116` | resolved | ¥0.089 | resolved | ¥0.323 | resolved | ¥0.123 |
| 18 | `pytest-dev__pytest-7373` | resolved | ¥0.077 | resolved | ¥0.225 | resolved | ¥0.055 |
| 19 | `pytest-dev__pytest-8365` | resolved | ¥0.078 | unresolved | ¥0.331 | unresolved | ¥0.161 |
| 20 | `pytest-dev__pytest-9359` | resolved | ¥0.285 | resolved | ¥0.258 | resolved | ¥0.129 |
| 21 | `django__django-11001` | resolved | ¥0.096 | resolved | ¥0.160 | resolved | ¥0.100 |
| 22 | `django__django-11564` | empty | ¥0.275 | empty | ¥0.639 | resolved | ¥0.489 |
| 23 | `sympy__sympy-13971` | resolved | ¥0.027 | resolved | ¥0.100 | resolved | ¥0.066 |
| 24 | `scikit-learn__scikit-learn-11281` | resolved | ¥0.367 | resolved | ¥0.511 | resolved | ¥0.297 |
| 25 | `psf__requests-1963` | unresolved | ¥0.187 | unresolved | ¥0.172 | unresolved | ¥0.288 |
| 26 | `django__django-11133` | resolved | ¥0.099 | resolved | ¥0.081 | resolved | ¥0.071 |
| 27 | `sympy__sympy-12419` | empty | ¥0.582 | empty | ¥0.425 | empty | ¥0.211 |
| 28 | `matplotlib__matplotlib-23964` | resolved | ¥0.032 | empty | ¥0.019 | resolved | ¥0.056 |
| 29 | `sphinx-doc__sphinx-7686` | empty | ¥0.446 | empty | ¥0.282 | empty | ¥0.510 |
| 30 | `pytest-dev__pytest-7220` | empty | ¥0.439 | empty | ¥0.526 | empty | ¥0.592 |
