# B 4.2 在陌生仓库上的定位表现

A7-Lite · 3b64558 · 第一批 SWE-bench Lite Test 30 题

**结论**　Hybrid 扩大了前八个位置的覆盖范围，前三名的优势没有从 Dev 延续到这批 Test。Lite 与 Hybrid 在同一批题上各命中 11 道，只有 9 道重合。建议先保留 Lite 作为首轮对照，单独验证 Hybrid 如何选出三条提示。

## 1　可比范围

这批 Test 的 12 个仓库与 Dev 的 6 个仓库没有重合。V1 采用同一代码版本的历史检索记录，Lite 和 Hybrid 重新离线检索。只要命中参考补丁修改的任一已有函数就计一题，路径、限定名和起始行须一致。参考补丁只用于事后评分。django-11564 和 scikit-learn-13439 无可映射的已有函数，未计入函数分母。下文文件命中也仅以这 28 道题的目标函数所在文件计算。

这是团队过去评测过的题集，适合版本复测。Dev 参与了规则设计，Dev 与 Test 的差距不能全归因于某项规则。没有运行补丁生成或官方判分，定位命中也不等于修复成功。

## 2　跨仓库表现

| 版本 | Dev 函数前三 | Test 函数前三 | 变动（百分点） | Test 函数前八 | Test 文件前三 | Test 文件前八 |
|---|---:|---:|---:|---:|---:|---:|
|V1|14/21（66.7%）|8/28（28.6%）|-38.1|12/28|18/28|23/28|
|Lite|15/21（71.4%）|11/28（39.3%）|-32.1|15/28|19/28|23/28|
|Hybrid|18/21（85.7%）|11/28（39.3%）|-46.4|18/28|19/28|23/28|

首轮提示与排名是两个口径。按首轮导航文本中是否明确出现路径、起始行和函数名核对，Lite 覆盖 12/28，Hybrid 覆盖 11/28。Lite 在 django-12700 通过额外的 Issue call 提供了第 8 名的 cleanse_setting，Hybrid 把它排到第 7 名但只展示前三。V1 的完整上下文包括源码，不能直接以相同的三行地址口径比较。

Hybrid 每题导航正文估计 54.8 tokens，Lite 为 82.2，V1 为 11921.8。按 30 道题平均，以本地 o200k_base 估算。Hybrid 比 Lite 每题少约 27 个导航 tokens，本地检索平均耗时却从 1.70 秒增加到 6.04 秒，不含公共索引构建。这不能证明整轮 API 成本下降。

## 3　哪些仓库发生了变化

| 仓库 | 可评题 | V1 前三 | Lite 前三 | Hybrid 前三 | Hybrid 前八 |
|---|---:|---:|---:|---:|---:|
|astropy/astropy|1|0|0|0|0|
|django/django|7|2|3|2|5|
|matplotlib/matplotlib|3|1|1|2|3|
|mwaskom/seaborn|1|0|0|0|0|
|pallets/flask|1|1|1|1|1|
|psf/requests|1|1|1|1|1|
|pydata/xarray|1|0|0|0|1|
|pylint-dev/pylint|1|1|1|1|1|
|pytest-dev/pytest|2|0|0|0|0|
|scikit-learn/scikit-learn|2|0|1|1|1|
|sphinx-doc/sphinx|2|0|0|1|2|
|sympy/sympy|6|2|3|2|3|

Hybrid 相对 Lite 在 matplotlib-23964（6 → 3）、sphinx-8721（4 → 3）上新进入前三，在 django-13933（3 → 6）、sympy-24909（3 → 5）上掉出前三。Hybrid 的前八保留了 Lite 原有的全部 15 道命中，新增 django-12708、matplotlib-23987 和 xarray-3364，三道都停在第 4 至 8 名。

## 4　为什么在 Dev 上更好

Dev 的 21 道可评分题里，有 11 道在题面直接出现目标函数短名，Hybrid 前三命中 11/11。Test 只有 8/28 出现目标函数短名，命中 6/8。剩下没有直接点名的题，Dev 命中 7/10，Test 命中 5/20。这说明显式函数名能够解释部分差异，但同样缺少名字时，Test 也更难。函数短名按区分大小写、完整标识符匹配，包含报错栈。这是事后分组，不能在检索时用目标标签选策略。

## 5　17 道未进入前三的题

| 题目 | 目标函数（任一即可） | 最早目标文件排名 | 最早函数排名 | 问题类型 |
|---|---|---:|---:|---|
|astropy__astropy-12907|_cstack|1|—|文件已在前八，函数未进前八|
|django__django-11001|SQLCompiler.__init__|1|—|文件已在前八，函数未进前八|
|django__django-12700|SafeExceptionReporterFilter.cleanse_setting|1|7|函数已在第 4–8 名|
|django__django-12708|BaseDatabaseSchemaEditor.alter_index_together|6|8|函数已在第 4–8 名|
|django__django-13933|ModelChoiceField.to_python|1|6|函数已在第 4–8 名|
|django__django-16041|BaseFormSet.empty_form|5|—|文件已在前八，函数未进前八|
|matplotlib__matplotlib-23987|Figure.__init__|4|4|函数已在第 4–8 名|
|mwaskom__seaborn-2848|HueMapping._lookup_single|5|—|文件已在前八，函数未进前八|
|pydata__xarray-3364|_dataset_concat|1|7|函数已在第 4–8 名|
|pytest-dev__pytest-5103|AssertionRewriter.visit_Call_35|2|—|文件已在前八，函数未进前八|
|pytest-dev__pytest-7220|Node._repr_failure_py|—|—|文件未进前八|
|scikit-learn__scikit-learn-11281|BaseMixture.fit|—|—|文件未进前八|
|sphinx-doc__sphinx-7686|generate_autosummary_content|1|5|函数已在第 4–8 名|
|sympy__sympy-12419|Identity._entry、MatrixElement._eval_derivative|—|—|文件未进前八|
|sympy__sympy-13971|LatexPrinter._print_SeqFormula|—|—|文件未进前八|
|sympy__sympy-21627|Abs.eval|—|—|文件未进前八|
|sympy__sympy-24909|Prefix.__mul__、Prefix.__truediv__|2|5|函数已在第 4–8 名|

## 6　下一轮优先验证

1. 冻结已比较的版本。在 Dev 上只改提示选择，保持三条和相同字符预算。对比保留 Lite 的显式调用线索、减少同一类及其构造方法重复占位两种做法。记录实际可见命中、丢掉的旧命中和平均正文长度。
2. 对文件已找对但函数未入前八的题，在候选文件里追踪一层调用与实现关系，单独观察函数前八是否增加。对文件未入前八的题先改文件检索。
3. 固定规则后再复测另一批。两批都用于过旧版评测，若要报告未见题泛化，应另留一批从未调过参的题。

[查看原始排名和首轮提示](navigation-test30.md) · [查看 Dev 对比](navigation-dev.md)
