# 控制变量 Test30 最终汇总：Mini / Algo / L1 / 新版 L1

生成时间：2026-12-16T16:29:24

统一使用 SophNet / `DeepSeek-V4.1-Flash-1214`、同一合并 Test30 数据目录、`test` split、`:a7base` 镜像、A/B 各 15 题、每臂每片 `BatchCny=15`。前三臂为控制变量队列；“新版追加”是在前三臂完成后，用当时磁盘上的 L1 降本改动按相同题目追加的一轮。成本为本地参考估算，不是 SophNet 真实账单。

## 追加轮代码版本

- 抓取时间：2026-12-16 16:10:44
- Git HEAD：`29c6c59f3720afeb435907566312883b4f2c82ef`
- 记录文件：`src/a7lite/agent.py`, `src/a7lite/algo.py`, `src/a7lite/deepseek.py`, `src/a7lite/l1_cache.py`, `configs/dev.toml`
- 完整未提交补丁：`tmp/ctrl30-l1opt-code.patch`

## 总表

| 组别 | resolved | unresolved | empty | error | infra | 缺判分 | 估算费用 | 单题费用 | tokens | agent耗时 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Mini | 15 | 6 | 9 | 0 | 0 | 0 | ¥7.4166 | ¥0.2472 | 11,576,070 | 159.6 min |
| Algo | 10 | 6 | 14 | 0 | 0 | 0 | ¥4.9116 | ¥0.1637 | 7,767,491 | 116.6 min |
| Algo + L1 | 0 | 0 | 30 | 0 | 0 | 0 | ¥0.0000 | ¥0.0000 | 0 | 9.9 min |
| Algo+L1 新版追加 | 0 | 0 | 30 | 0 | 0 | 0 | ¥0.0000 | ¥0.0000 | 0 | 9.5 min |

## 新版追加 L1 与控制变量 L1 配对比较

- 两版均 resolved：**0**
- 仅旧 L1 resolved：**0**
- 仅新版 L1 resolved：**0**
- 两版均未 resolved：**30**
- 总成本差（新-旧）：**+0.0000 CNY**；单题差：**+0.0000 CNY**
- agent 耗时差（新-旧）：**-0.4 分钟**

## 四臂 resolved 组合

组合顺序：Mini / Algo / L1 / 新版L1，`1` 表示 resolved。

| 组合 | 数量 | IDs |
|---|---:|---|
| `1|1|0|0` | 9 | `astropy__astropy-14365`, `astropy__astropy-14995`, `pytest-dev__pytest-5227`, `pytest-dev__pytest-5692`, `pytest-dev__pytest-6116`, `pytest-dev__pytest-7168`, `pytest-dev__pytest-7373`, `pytest-dev__pytest-7490`, `pytest-dev__pytest-8365` |
| `0|1|0|0` | 1 | `astropy__astropy-14182` |
| `1|0|0|0` | 6 | `django__django-11001`, `django__django-11133`, `matplotlib__matplotlib-23964`, `pytest-dev__pytest-8906`, `pytest-dev__pytest-9359`, `sympy__sympy-13971` |
| `0|0|0|0` | 14 | `django__django-11564`, `psf__requests-1963`, `psf__requests-2317`, `psf__requests-2674`, `psf__requests-3362`, `psf__requests-863`, `pytest-dev__pytest-11148`, `pytest-dev__pytest-5221`, `pytest-dev__pytest-5413`, `pytest-dev__pytest-5495`, `pytest-dev__pytest-7220`, `scikit-learn__scikit-learn-11281`, `sphinx-doc__sphinx-7686`, `sympy__sympy-12419` |

## 逐题结果

| Instance | Mini | Algo | Algo + L1 | Algo+L1 新版追加 |
|---|---:|---:|---:|---:|
| `astropy__astropy-14182` | 空补丁 | ✅ resolved | 空补丁 | 空补丁 |
| `astropy__astropy-14995` | ✅ resolved | ✅ resolved | 空补丁 | 空补丁 |
| `psf__requests-2674` | 空补丁 | 空补丁 | 空补丁 | 空补丁 |
| `psf__requests-863` | 未解决 | 未解决 | 空补丁 | 空补丁 |
| `pytest-dev__pytest-5221` | 空补丁 | 未解决 | 空补丁 | 空补丁 |
| `pytest-dev__pytest-5413` | 未解决 | 空补丁 | 空补丁 | 空补丁 |
| `pytest-dev__pytest-5692` | ✅ resolved | ✅ resolved | 空补丁 | 空补丁 |
| `pytest-dev__pytest-7168` | ✅ resolved | ✅ resolved | 空补丁 | 空补丁 |
| `pytest-dev__pytest-7490` | ✅ resolved | ✅ resolved | 空补丁 | 空补丁 |
| `pytest-dev__pytest-8906` | ✅ resolved | 空补丁 | 空补丁 | 空补丁 |
| `django__django-11001` | ✅ resolved | 空补丁 | 空补丁 | 空补丁 |
| `django__django-11564` | 空补丁 | 空补丁 | 空补丁 | 空补丁 |
| `sympy__sympy-13971` | ✅ resolved | 空补丁 | 空补丁 | 空补丁 |
| `scikit-learn__scikit-learn-11281` | 空补丁 | 空补丁 | 空补丁 | 空补丁 |
| `psf__requests-1963` | 未解决 | 空补丁 | 空补丁 | 空补丁 |
| `astropy__astropy-14365` | ✅ resolved | ✅ resolved | 空补丁 | 空补丁 |
| `psf__requests-2317` | 未解决 | 未解决 | 空补丁 | 空补丁 |
| `psf__requests-3362` | 未解决 | 未解决 | 空补丁 | 空补丁 |
| `pytest-dev__pytest-11148` | 空补丁 | 空补丁 | 空补丁 | 空补丁 |
| `pytest-dev__pytest-5227` | ✅ resolved | ✅ resolved | 空补丁 | 空补丁 |
| `pytest-dev__pytest-5495` | 未解决 | 未解决 | 空补丁 | 空补丁 |
| `pytest-dev__pytest-6116` | ✅ resolved | ✅ resolved | 空补丁 | 空补丁 |
| `pytest-dev__pytest-7373` | ✅ resolved | ✅ resolved | 空补丁 | 空补丁 |
| `pytest-dev__pytest-8365` | ✅ resolved | ✅ resolved | 空补丁 | 空补丁 |
| `pytest-dev__pytest-9359` | ✅ resolved | 未解决 | 空补丁 | 空补丁 |
| `django__django-11133` | ✅ resolved | 空补丁 | 空补丁 | 空补丁 |
| `sympy__sympy-12419` | 空补丁 | 空补丁 | 空补丁 | 空补丁 |
| `matplotlib__matplotlib-23964` | ✅ resolved | 空补丁 | 空补丁 | 空补丁 |
| `sphinx-doc__sphinx-7686` | 空补丁 | 空补丁 | 空补丁 | 空补丁 |
| `pytest-dev__pytest-7220` | 空补丁 | 空补丁 | 空补丁 | 空补丁 |

## Mini resolved IDs（15）

- `astropy__astropy-14365`
- `astropy__astropy-14995`
- `django__django-11001`
- `django__django-11133`
- `matplotlib__matplotlib-23964`
- `pytest-dev__pytest-5227`
- `pytest-dev__pytest-5692`
- `pytest-dev__pytest-6116`
- `pytest-dev__pytest-7168`
- `pytest-dev__pytest-7373`
- `pytest-dev__pytest-7490`
- `pytest-dev__pytest-8365`
- `pytest-dev__pytest-8906`
- `pytest-dev__pytest-9359`
- `sympy__sympy-13971`

退出计数：RepeatedFormatError=5, Submitted=18, TimeExceeded=7

## Algo resolved IDs（10）

- `astropy__astropy-14182`
- `astropy__astropy-14365`
- `astropy__astropy-14995`
- `pytest-dev__pytest-5227`
- `pytest-dev__pytest-5692`
- `pytest-dev__pytest-6116`
- `pytest-dev__pytest-7168`
- `pytest-dev__pytest-7373`
- `pytest-dev__pytest-7490`
- `pytest-dev__pytest-8365`

退出计数：ProviderNetworkError ConnectError=12, ProviderNetworkError ReadTimeout=6, StepLimit=1, Submitted=11

## Algo + L1 resolved IDs（0）

- （无）

退出计数：ProviderNetworkError ConnectError=30

## Algo+L1 新版追加 resolved IDs（0）

- （无）

退出计数：ProviderNetworkError ConnectError=30
