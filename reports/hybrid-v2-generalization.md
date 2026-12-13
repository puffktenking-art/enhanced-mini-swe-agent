# 4.2 Hybrid V2 第二批 Test 对比

本地代码版本 `68ebdc7`。检索代码在第二批运行前已经固定。V1 使用对应题目同一提交上的历史结果，其余三版离线重算。未使用模型 API 或运行修复。

第二批共 30 题，来自 12 个仓库。与第一批仓库相同，题目和基准提交无重合。与 Dev 仓库没有重合。26 道题的参考改动能对应到基准版本中的函数。无可映射函数的题为 django__django-10914、django__django-14411、django__django-15400、django__django-15902。所有命中指标只统计可评分题，提示长度统计全部题。

## 1　首次定位

目标函数须同时匹配路径、限定名与起始行。每题至少匹配一个参考函数即计一次。首轮可见要求短提示中出现完整地址，可以来自补充项。V1 注入整段上下文，不按短提示口径评分。

|版本|Dev 前三|第二批前三|前三变化（百分点）|第二批前八|第二批首轮可见|提示 Token 均值|
|---|---:|---:|---:|---:|---:|---:|
|V1|14/21（66.7%）|11/26（42.3%）|-24.4|13/26（50.0%）|—|11834.2|
|Lite|15/21（71.4%）|13/26（50.0%）|-21.4|14/26（53.8%）|13/26（50.0%）|87.3|
|Hybrid|18/21（85.7%）|12/26（46.2%）|-39.6|14/26（53.8%）|12/26（46.2%）|55.1|
|Hybrid V2|18/21（85.7%）|14/26（53.8%）|-31.9|15/26（57.7%）|15/26（57.7%）|98.2|

## 2　相对旧 Hybrid 的变化

- 旧 Hybrid 前三命中的 12 道题全部保留。xarray-4094 的 `DataArray.to_unstacked_dataset` 从第 5 升到第 2，sympy-18835 的 `uniq` 从前八以外升到第 3。两者的入选依据都包含题目里出现的函数调用。
- Lite 在 requests-2148 将 `Response.iter_content` 排在第 2，Hybrid 和 V2 均排第 5。V2 通过补充行显示了它，弥补了前三缺失。
- 前三配对比较有 2 道题发生得失。以不一致的题目做双侧精确符号检验，p = 0.500。单批样本少，同仓库题目可能相关，仅作描述性参考。

## 3　同等位置数量的对照

旧 Hybrid 实际只给三条。如果沿用原排名、直接展示前五，能覆盖 14/26（53.8%），模拟导航正文平均 92.0 tokens。V2 提供最多五条，覆盖 15/26（57.7%），其中 30/30 题给足五条。只对比位置数，文本长度并非完全相同。这里的长度用本地 o200k_base 估计，不能代表真实账单。

若直接取 V2 前五也覆盖完全相同的 15 道题。第二批暂时没有显示出额外线索选择策略相对直接取前五的优势。

V2 前八有 23 道找对目标文件，却只有 15 道找到目标函数。12 道未进前三的题中，1 道在第 4 至 8 名，8 道已找到文件但函数未进前八，3 道连文件也未进前八。建议下一轮先研究这 8 道的文件内定位，再扩大候选数量。第二批已经看过结果，应另留未参与设计的题验证后续版本。

## 4　按仓库拆分

|仓库|题数|V1 前三|Lite 前三|Hybrid 前三|V2 前三|V2 首轮可见|
|---|---:|---:|---:|---:|---:|---:|
|astropy/astropy|1|1|1|1|1|1|
|django/django|4|2|3|3|3|3|
|matplotlib/matplotlib|3|2|2|2|2|2|
|mwaskom/seaborn|1|1|1|1|1|1|
|pallets/flask|1|0|0|0|0|0|
|psf/requests|1|1|1|0|0|1|
|pydata/xarray|1|0|0|0|1|1|
|pylint-dev/pylint|1|0|0|0|0|0|
|pytest-dev/pytest|2|1|2|2|2|2|
|scikit-learn/scikit-learn|3|2|2|2|2|2|
|sphinx-doc/sphinx|2|1|1|1|1|1|
|sympy/sympy|6|0|0|0|1|1|

## 5　逐题检查

— 表示前八未命中。下表的函数名仅用于事后核对。

|题目|V1|Lite|Hybrid|V2|V2 导航|参考函数|
|---|---:|---:|---:|---:|---|---|
|astropy__astropy-7746|3|2|3|2|前三|`WCS._array_converter`|
|django__django-11742|—|—|—|—|未出现|`Field._check_choices`|
|django__django-13551|1|1|1|1|前三|`PasswordResetTokenGenerator._make_hash_value`|
|django__django-13590|1|1|1|1|前三|`Query.resolve_lookup_value`|
|django__django-16046|4|3|2|3|前三|`format`|
|matplotlib__matplotlib-22711|1|2|3|2|前三|`RangeSlider._update`、`RangeSlider._update_val_from_pos`、`RangeSlider.set_val`|
|matplotlib__matplotlib-23563|—|—|—|—|未出现|`Line3D.set_3d_properties`|
|matplotlib__matplotlib-25498|3|1|1|1|前三|`Colorbar.__init__`、`Colorbar._process_values`|
|mwaskom__seaborn-3190|3|3|3|3|前三|`ContinuousBase._setup`|
|pallets__flask-5063|—|—|—|—|未出现|`routes_command`|
|psf__requests-2148|2|2|5|5|仅补充|`Response.iter_content`|
|pydata__xarray-4094|—|6|5|2|前三|`DataArray.to_unstacked_dataset`|
|pylint-dev__pylint-7228|—|—|—|—|未出现|`_regexp_csv_transfomer`|
|pytest-dev__pytest-11143|4|2|2|3|前三|`AssertionRewriter.run`|
|pytest-dev__pytest-7432|1|1|2|1|前三|`pytest_runtest_makereport`|
|scikit-learn__scikit-learn-10949|3|2|1|1|前三|`check_array`|
|scikit-learn__scikit-learn-13142|—|—|—|—|未出现|`BaseMixture.fit_predict`|
|scikit-learn__scikit-learn-15512|2|3|2|2|前三|`AffinityPropagation.predict`、`affinity_propagation`|
|sphinx-doc__sphinx-7738|—|—|—|—|未出现|`GoogleDocstring._escape_args_and_kwargs`|
|sphinx-doc__sphinx-7975|1|2|1|1|前三|`IndexEntries.create_index`|
|sympy__sympy-14317|—|—|—|—|未出现|`LatexPrinter._print_FourierSeries`|
|sympy__sympy-16281|—|—|—|—|未出现|`PrettyPrinter._print_Product`|
|sympy__sympy-16988|—|—|—|—|未出现|`Intersection.__new__`|
|sympy__sympy-18835|—|—|—|3|前三|`uniq`|
|sympy__sympy-21171|—|—|—|—|未出现|`LatexPrinter._print_SingularityFunction`|
|sympy__sympy-23262|—|—|—|—|未出现|`_recursive_to_string`|

[逐题首轮提示](navigation-v2-second30.md) · [Dev 对照](navigation-v2-dev.md)
