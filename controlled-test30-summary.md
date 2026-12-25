# 控制变量 Test30：Mini vs Algo vs Algo+L1

生成时间：2026-12-16T16:08:14

统一使用 SophNet / `DeepSeek-V4.1-Flash-1214`、同一合并 Test30 数据目录、`test` split、`:a7base` 镜像、A/B 各 15 题、每臂每片 `BatchCny=15`；三组仅 enable 模块不同。成本为本地估算，不是 SophNet 真实账单。

| 组别 | resolved | unresolved | empty | error | infra | 缺判分 | 估算费用 | 单题费用 | tokens | agent耗时 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Mini | 15 | 6 | 9 | 0 | 0 | 0 | ¥7.4166 | ¥0.2472 | 11,576,070 | 159.6 min |
| Algo | 10 | 6 | 14 | 0 | 0 | 0 | ¥4.9116 | ¥0.1637 | 7,767,491 | 116.6 min |
| Algo + L1 | 0 | 0 | 30 | 0 | 0 | 0 | ¥0.0000 | ¥0.0000 | 0 | 9.9 min |

## Resolved 集合重叠

| 类别 | 数量 | IDs |
|---|---:|---|
| 三者均通过 | 0 | — |
| 仅 Mini 与 Algo 通过 | 9 | astropy__astropy-14365, astropy__astropy-14995, pytest-dev__pytest-5227, pytest-dev__pytest-5692, pytest-dev__pytest-6116, pytest-dev__pytest-7168, pytest-dev__pytest-7373, pytest-dev__pytest-7490, pytest-dev__pytest-8365 |
| 仅 Mini 与 Algo+L1 通过 | 0 | — |
| 仅 Algo 与 Algo+L1 通过 | 0 | — |
| 仅 Mini 通过 | 6 | django__django-11001, django__django-11133, matplotlib__matplotlib-23964, pytest-dev__pytest-8906, pytest-dev__pytest-9359, sympy__sympy-13971 |
| 仅 Algo 通过 | 1 | astropy__astropy-14182 |
| 仅 Algo+L1 通过 | 0 | — |
| 三者均未通过 | 14 | django__django-11564, psf__requests-1963, psf__requests-2317, psf__requests-2674, psf__requests-3362, psf__requests-863, pytest-dev__pytest-11148, pytest-dev__pytest-5221, pytest-dev__pytest-5413, pytest-dev__pytest-5495, pytest-dev__pytest-7220, scikit-learn__scikit-learn-11281, sphinx-doc__sphinx-7686, sympy__sympy-12419 |

## 逐题结果

| Instance | Mini | Algo | Algo+L1 | Mini exit | Algo exit | L1 exit |
|---|---|---|---|---|---|---|
| `astropy__astropy-14182` | 空补丁 | ✅ resolved | 空补丁 | RepeatedFormatError | Submitted | ProviderNetworkError ConnectError |
| `astropy__astropy-14995` | ✅ resolved | ✅ resolved | 空补丁 | Submitted | Submitted | ProviderNetworkError ConnectError |
| `psf__requests-2674` | 空补丁 | 空补丁 | 空补丁 | TimeExceeded | ProviderNetworkError ReadTimeout | ProviderNetworkError ConnectError |
| `psf__requests-863` | 未解决 | 未解决 | 空补丁 | Submitted | Submitted | ProviderNetworkError ConnectError |
| `pytest-dev__pytest-5221` | 空补丁 | 未解决 | 空补丁 | RepeatedFormatError | ProviderNetworkError ReadTimeout | ProviderNetworkError ConnectError |
| `pytest-dev__pytest-5413` | 未解决 | 空补丁 | 空补丁 | TimeExceeded | ProviderNetworkError ReadTimeout | ProviderNetworkError ConnectError |
| `pytest-dev__pytest-5692` | ✅ resolved | ✅ resolved | 空补丁 | Submitted | Submitted | ProviderNetworkError ConnectError |
| `pytest-dev__pytest-7168` | ✅ resolved | ✅ resolved | 空补丁 | Submitted | Submitted | ProviderNetworkError ConnectError |
| `pytest-dev__pytest-7490` | ✅ resolved | ✅ resolved | 空补丁 | TimeExceeded | ProviderNetworkError ConnectError | ProviderNetworkError ConnectError |
| `pytest-dev__pytest-8906` | ✅ resolved | 空补丁 | 空补丁 | Submitted | ProviderNetworkError ConnectError | ProviderNetworkError ConnectError |
| `django__django-11001` | ✅ resolved | 空补丁 | 空补丁 | Submitted | ProviderNetworkError ConnectError | ProviderNetworkError ConnectError |
| `django__django-11564` | 空补丁 | 空补丁 | 空补丁 | TimeExceeded | ProviderNetworkError ConnectError | ProviderNetworkError ConnectError |
| `sympy__sympy-13971` | ✅ resolved | 空补丁 | 空补丁 | Submitted | ProviderNetworkError ConnectError | ProviderNetworkError ConnectError |
| `scikit-learn__scikit-learn-11281` | 空补丁 | 空补丁 | 空补丁 | TimeExceeded | ProviderNetworkError ConnectError | ProviderNetworkError ConnectError |
| `psf__requests-1963` | 未解决 | 空补丁 | 空补丁 | Submitted | ProviderNetworkError ConnectError | ProviderNetworkError ConnectError |
| `astropy__astropy-14365` | ✅ resolved | ✅ resolved | 空补丁 | Submitted | Submitted | ProviderNetworkError ConnectError |
| `psf__requests-2317` | 未解决 | 未解决 | 空补丁 | Submitted | Submitted | ProviderNetworkError ConnectError |
| `psf__requests-3362` | 未解决 | 未解决 | 空补丁 | Submitted | Submitted | ProviderNetworkError ConnectError |
| `pytest-dev__pytest-11148` | 空补丁 | 空补丁 | 空补丁 | RepeatedFormatError | ProviderNetworkError ReadTimeout | ProviderNetworkError ConnectError |
| `pytest-dev__pytest-5227` | ✅ resolved | ✅ resolved | 空补丁 | Submitted | StepLimit | ProviderNetworkError ConnectError |
| `pytest-dev__pytest-5495` | 未解决 | 未解决 | 空补丁 | TimeExceeded | ProviderNetworkError ReadTimeout | ProviderNetworkError ConnectError |
| `pytest-dev__pytest-6116` | ✅ resolved | ✅ resolved | 空补丁 | Submitted | Submitted | ProviderNetworkError ConnectError |
| `pytest-dev__pytest-7373` | ✅ resolved | ✅ resolved | 空补丁 | Submitted | Submitted | ProviderNetworkError ConnectError |
| `pytest-dev__pytest-8365` | ✅ resolved | ✅ resolved | 空补丁 | Submitted | Submitted | ProviderNetworkError ConnectError |
| `pytest-dev__pytest-9359` | ✅ resolved | 未解决 | 空补丁 | Submitted | ProviderNetworkError ReadTimeout | ProviderNetworkError ConnectError |
| `django__django-11133` | ✅ resolved | 空补丁 | 空补丁 | Submitted | ProviderNetworkError ConnectError | ProviderNetworkError ConnectError |
| `sympy__sympy-12419` | 空补丁 | 空补丁 | 空补丁 | TimeExceeded | ProviderNetworkError ConnectError | ProviderNetworkError ConnectError |
| `matplotlib__matplotlib-23964` | ✅ resolved | 空补丁 | 空补丁 | Submitted | ProviderNetworkError ConnectError | ProviderNetworkError ConnectError |
| `sphinx-doc__sphinx-7686` | 空补丁 | 空补丁 | 空补丁 | RepeatedFormatError | ProviderNetworkError ConnectError | ProviderNetworkError ConnectError |
| `pytest-dev__pytest-7220` | 空补丁 | 空补丁 | 空补丁 | RepeatedFormatError | ProviderNetworkError ConnectError | ProviderNetworkError ConnectError |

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
