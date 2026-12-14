# B 4.2 · 模型调用前的定位对比

Original 为原 4.2 V1 的前八项完整上下文，Lite 为当前 B 的前三项和附加线索，Hybrid 在本地融合排序，只显示前三项。Hit@K 要求至少一个已有函数的路径、限定名和起始行均匹配。标签由原修复改动映射到修复前源码，仅在评分时使用。无可映射函数的题仅计入长度与耗时。Top 8 衡量内部候选，不能视为前三项展示命中。长度用本地 o200k_base 估计，只计检索正文，不代表 DeepSeek 实付费用。耗时不含构建公共索引。

|数据|版本|Top 1|Top 3|Top 8|MRR@3|平均 Token|平均检索秒数|
|---|---|---:|---:|---:|---:|---:|---:|
|test30|Original|5/28|8/28|12/28|0.226|11921.8|—|
|test30|Lite|7/28|11/28|15/28|0.310|82.2|1.7|
|test30|Hybrid|7/28|11/28|18/28|0.304|54.8|6.04|

## 相对 Lite 的变化

- django__django-12700　8 → 7
- django__django-12708　前八外 → 8
- django__django-13933　3 → 6
- matplotlib__matplotlib-23964　6 → 3
- matplotlib__matplotlib-23987　前八外 → 4
- pydata__xarray-3364　前八外 → 7
- pylint-dev__pylint-7993　1 → 2
- scikit-learn__scikit-learn-14894　2 → 3
- sphinx-doc__sphinx-7686　6 → 5
- sphinx-doc__sphinx-8721　4 → 3
- sympy__sympy-16503　2 → 1
- sympy__sympy-24909　3 → 5

## 每题首个目标函数的排名

— 表示前八项未命中，N/A 表示没有可映射函数。

|题目|Original|Lite|Hybrid|Hybrid Token|
|---|---:|---:|---:|---:|
|astropy__astropy-12907|—|—|—|54|
|django__django-11001|—|—|—|55|
|django__django-11133|2|1|1|48|
|django__django-11564|N/A|N/A|N/A|51|
|django__django-12497|1|1|1|74|
|django__django-12700|—|8|7|44|
|django__django-12708|—|—|8|62|
|django__django-13933|—|3|6|55|
|django__django-16041|—|—|—|62|
|matplotlib__matplotlib-23964|5|6|3|53|
|matplotlib__matplotlib-23987|—|—|4|53|
|matplotlib__matplotlib-24149|1|1|1|63|
|mwaskom__seaborn-2848|—|—|—|53|
|pallets__flask-4992|1|1|1|46|
|psf__requests-1963|2|1|1|43|
|pydata__xarray-3364|—|—|7|46|
|pylint-dev__pylint-7993|3|1|2|58|
|pytest-dev__pytest-5103|—|—|—|50|
|pytest-dev__pytest-7220|—|—|—|55|
|scikit-learn__scikit-learn-11281|—|—|—|57|
|scikit-learn__scikit-learn-13439|N/A|N/A|N/A|49|
|scikit-learn__scikit-learn-14894|5|2|3|57|
|sphinx-doc__sphinx-7686|—|6|5|60|
|sphinx-doc__sphinx-8721|4|4|3|46|
|sympy__sympy-12419|—|—|—|64|
|sympy__sympy-13971|8|—|—|47|
|sympy__sympy-16503|1|2|1|62|
|sympy__sympy-21627|—|—|—|62|
|sympy__sympy-24152|1|1|1|59|
|sympy__sympy-24909|—|3|5|56|

## 首次提供给模型的位置

以下为 Hybrid 首轮导航正文。frame 表示报错栈，API 表示题目提及的方法名，constructor 表示构造函数，options 表示不同输入对应的分支判断，name 和 name~ 表示名称匹配及近似匹配，lex 和 lite 表示检索排序。这些位置供模型核查。离线结果不衡量最终修复率。

### astropy__astropy-12907

~~~text
astropy/modeling/separable.py:66-102 separability_matrix [name]
astropy/modeling/functional_models.py:1327-1381 Linear1D [lex]
astropy/modeling/separable.py:27-63 is_separable [lex]
~~~

### django__django-11001

~~~text
django/db/models/sql/compiler.py:252-362 SQLCompiler.get_order_by [API]
django/db/models/sql/compiler.py:58-134 SQLCompiler.get_group_by [lex]
django/db/models/expressions.py:677-681 RawSQL.__init__ [constructor]
~~~

### django__django-11133

~~~text
django/http/response.py:223-237 HttpResponseBase.make_bytes [lex]
django/http/response.py:287-290 HttpResponse.__init__ [constructor]
django/http/response.py:278-341 HttpResponse [name]
~~~

### django__django-11564

~~~text
django/template/defaulttags.py:1316-1379 url [lex]
django/conf/urls/__init__.py:12-13 url [lex]
django/contrib/staticfiles/storage.py:150-202 HashedFilesMixin.url_converter [lex]
~~~

### django__django-12497

~~~text
django/db/models/fields/related.py:1235-1426 ManyToManyField._check_relationship_model [lex]
django/db/models/fields/related.py:1606-1643 ManyToManyField.contribute_to_class [lex]
django/db/models/base.py:1344-1373 Model._check_m2m_through_same_relationship [lex]
~~~

### django__django-12700

~~~text
django/views/debug.py:104-113 SafeExceptionReporterFilter.get_safe_settings [API]
django/template/context_processors.py:35-49 debug [lex]
django/template/defaultfilters.py:902-907 pprint [lex]
~~~

### django__django-12708

~~~text
django/db/backends/sqlite3/schema.py:140-305 DatabaseSchemaEditor._remake_table [lex]
django/db/migrations/state.py:398-524 ModelState.from_model [lex]
django/db/backends/mysql/schema.py:115-129 DatabaseSchemaEditor._delete_composed_index [lex]
~~~

### django__django-13933

~~~text
django/forms/models.py:1196-1215 ModelChoiceField.__init__ [constructor]
django/forms/models.py:1337-1372 ModelMultipleChoiceField._check_values [lex]
django/forms/models.py:1186-1298 ModelChoiceField [name]
~~~

### django__django-16041

~~~text
django/contrib/admin/options.py:1748-1882 ModelAdmin._changeform_view [lex]
django/contrib/admin/options.py:1256-1318 ModelAdmin.render_change_form [lex]
django/contrib/admin/options.py:1914-2091 ModelAdmin.changelist_view [lex]
~~~

### matplotlib__matplotlib-23964

~~~text
lib/matplotlib/figure.py:3152-3275 Figure.savefig [frame]
lib/matplotlib/text.py:707-774 Text.draw [frame]
lib/matplotlib/backends/backend_ps.py:617-684 RendererPS.draw_text [frame]
~~~

### matplotlib__matplotlib-23987

~~~text
lib/matplotlib/pyplot.py:1285-1436 subplots [lex]
lib/matplotlib/pyplot.py:2249-2254 subplots_adjust [lex]
examples/units/basic_units.py:376-380 cos [lex]
~~~

### matplotlib__matplotlib-24149

~~~text
lib/matplotlib/axes/_axes.py:2153-2202 Axes._convert_dx [API]
lib/matplotlib/axes/_axes.py:2206-2499 Axes.bar [API]
lib/matplotlib/pyplot.py:1286-1437 subplots [lex]
~~~

### mwaskom__seaborn-2848

~~~text
seaborn/axisgrid.py:1976-2147 pairplot [lex]
seaborn/utils.py:532-631 load_dataset [lex]
seaborn/categorical.py:425-628 _CategoricalPlotter.establish_variables [lex]
~~~

### pallets__flask-4992

~~~text
src/flask/config.py:232-273 Config.from_file [API]
src/flask/config.py:275-292 Config.from_mapping [API]
src/flask/json/__init__.py:108-135 load [lex]
~~~

### psf__requests-1963

~~~text
requests/sessions.py:84-184 SessionRedirectMixin.resolve_redirects [lex]
requests/api.py:17-44 request [lex]
requests/sessions.py:205-254 Session.__init__ [lex]
~~~

### pydata__xarray-3364

~~~text
xarray/core/concat.py:10-131 concat [lex]
xarray/core/variable.py:2198-2232 concat [lex]
xarray/core/combine.py:707-854 auto_combine [lex]
~~~

### pylint-dev__pylint-7993

~~~text
pylint/reporters/text.py:198-206 TextReporter.handle_message [frame]
pylint/reporters/text.py:166-186 TextReporter.on_set_current_module [lex]
pylint/config/help_formatter.py:33-65 _HelpFormatter.get_long_description [lex]
~~~

### pytest-dev__pytest-5103

~~~text
src/_pytest/python_api.py:349-536 approx [lex]
src/_pytest/assertion/rewrite.py:343-364 _write_pyc [lex]
src/_pytest/compat.py:115-165 getfuncargnames [lex]
~~~

### pytest-dev__pytest-7220

~~~text
src/_pytest/monkeypatch.py:275-287 MonkeyPatch.chdir [lex]
src/_pytest/fixtures.py:1047-1161 fixture [lex]
src/_pytest/assertion/rewrite.py:1035-1052 try_makedirs [lex]
~~~

### scikit-learn__scikit-learn-11281

~~~text
sklearn/utils/estimator_checks.py:1184-1240 check_clustering [lex]
sklearn/cluster/birch.py:598-638 Birch._global_clustering [lex]
sklearn/preprocessing/data.py:2837-2901 power_transform [lex]
~~~

### scikit-learn__scikit-learn-13439

~~~text
sklearn/pipeline.py:129-132 Pipeline.__init__ [constructor]
sklearn/datasets/samples_generator.py:36-254 make_classification [lex]
sklearn/svm/classes.py:429-622 SVC [lex]
~~~

### scikit-learn__scikit-learn-14894

~~~text
sklearn/svm/base.py:106-212 BaseLibSVM.fit [frame]
sklearn/svm/base.py:296-313 BaseLibSVM.predict [frame]
sklearn/svm/base.py:261-294 BaseLibSVM._sparse_fit [frame]
~~~

### sphinx-doc__sphinx-7686

~~~text
sphinx/ext/autosummary/generate.py:293-386 generate_autosummary_docs [lex]
sphinx/ext/autosummary/generate.py:523-562 get_parser [lex]
sphinx/ext/autosummary/__init__.py:285-362 Autosummary.get_items [lex]
~~~

### sphinx-doc__sphinx-8721

~~~text
sphinx/ext/viewcode.py:279-295 setup [lex]
sphinx/cmd/quickstart.py:467-549 get_parser [lex]
sphinx/ext/viewcode.py:181-276 collect_pages [lex]
~~~

### sympy__sympy-12419

~~~text
sympy/assumptions/ask.py:796-828 AssumptionKeys.orthogonal [lex]
sympy/assumptions/ask.py:831-860 AssumptionKeys.unitary [lex]
sympy/solvers/solvers.py:2115-2310 solve_linear_system [lex]
~~~

### sympy__sympy-13971

~~~text
sympy/series/sequences.py:602-711 SeqFormula [name]
sympy/core/symbol.py:489-699 symbols [lex]
sympy/interactive/printing.py:250-435 init_printing [lex]
~~~

### sympy__sympy-16503

~~~text
sympy/printing/pretty/pretty.py:535-634 PrettyPrinter._print_Sum [lex]
sympy/utilities/runtests.py:891-946 split_list [lex]
sympy/printing/pretty/pretty.py:899-997 PrettyPrinter._print_BasisDependent [lex]
~~~

### sympy__sympy-21627

~~~text
sympy/functions/combinatorial/factorials.py:429-449 factorial2.eval [lex]
sympy/plotting/plot.py:674-768 LineOver1DRangeSeries.get_points [lex]
sympy/calculus/singularities.py:112-156 monotonicity_helper [lex]
~~~

### sympy__sympy-24152

~~~text
sympy/physics/quantum/tensorproduct.py:241-257 TensorProduct._eval_expand_tensorproduct [API]
sympy/core/function.py:2493-2822 expand [lex]
sympy/physics/quantum/qapply.py:30-130 qapply [lex]
~~~

### sympy__sympy-24909

~~~text
sympy/polys/polyutils.py:424-496 PicklableWithSlots [lex]
sympy/physics/units/prefixes.py:123-153 prefix_unit [lex]
sympy/simplify/simplify.py:420-760 simplify [lex]
~~~
