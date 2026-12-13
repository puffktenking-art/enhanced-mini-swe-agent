# 4.2 Hybrid V2 · second30

共 30 道题，涉及 12 个仓库。26 道可按已有函数评分。路径、限定名和起始行匹配任一参考改动函数即算命中。其余题只计入长度和耗时。首轮可见统计导航正文中的明确地址，含补充项。V1 历史完整源码不按短地址计分。Token 以离线 o200k_base 估算。没有调用模型或判定补丁。

|版本|函数 Top 1|Top 3|Top 8|首轮可见|文件 Top 3|MRR@3|平均 Token|
|---|---:|---:|---:|---:|---:|---:|---:|
|V1|5/26|11/26|13/26|—|19/26|0.282|11834.2|
|Lite|4/26|13/26|14/26|13/26|17/26|0.308|87.3|
|Hybrid|5/26|12/26|14/26|12/26|19/26|0.308|55.1|
|Hybrid V2|6/26|14/26|15/26|15/26|22/26|0.359|98.2|

## 逐题排名

— 表示前八未命中，N/A 表示无可映射函数。

|题目|V1|Lite|Hybrid|V2|V2 首轮可见|V2 Token|
|---|---:|---:|---:|---:|---|---:|
|astropy__astropy-7746|3|2|3|2|前三|121|
|django__django-10914|N/A|N/A|N/A|N/A|N/A|99|
|django__django-11742|—|—|—|—|未出现|92|
|django__django-13551|1|1|1|1|前三|109|
|django__django-13590|1|1|1|1|前三|92|
|django__django-14411|N/A|N/A|N/A|N/A|N/A|97|
|django__django-15400|N/A|N/A|N/A|N/A|N/A|85|
|django__django-15902|N/A|N/A|N/A|N/A|N/A|89|
|django__django-16046|4|3|2|3|前三|104|
|matplotlib__matplotlib-22711|1|2|3|2|前三|96|
|matplotlib__matplotlib-23563|—|—|—|—|未出现|116|
|matplotlib__matplotlib-25498|3|1|1|1|前三|101|
|mwaskom__seaborn-3190|3|3|3|3|前三|104|
|pallets__flask-5063|—|—|—|—|未出现|84|
|psf__requests-2148|2|2|5|5|补充|88|
|pydata__xarray-4094|—|6|5|2|前三|102|
|pylint-dev__pylint-7228|—|—|—|—|未出现|100|
|pytest-dev__pytest-11143|4|2|2|3|前三|95|
|pytest-dev__pytest-7432|1|1|2|1|前三|90|
|scikit-learn__scikit-learn-10949|3|2|1|1|前三|90|
|scikit-learn__scikit-learn-13142|—|—|—|—|未出现|93|
|scikit-learn__scikit-learn-15512|2|3|2|2|前三|114|
|sphinx-doc__sphinx-7738|—|—|—|—|未出现|98|
|sphinx-doc__sphinx-7975|1|2|1|1|前三|108|
|sympy__sympy-14317|—|—|—|—|未出现|96|
|sympy__sympy-16281|—|—|—|—|未出现|85|
|sympy__sympy-16988|—|—|—|—|未出现|105|
|sympy__sympy-18835|—|—|—|3|前三|92|
|sympy__sympy-21171|—|—|—|—|未出现|104|
|sympy__sympy-23262|—|—|—|—|未出现|97|

检索代码指纹 \`c44444d85b20819bb4cd3152f0141cc92f526bed6d387c9e00cd05f0d1638af9\`。V2 在共用候选之后平均增加 0.043 秒。

## V2 首轮导航正文

### astropy__astropy-7746

~~~text
astropy/wcs/wcs.py:1349-1354 WCS.wcs_pix2world [issue call]
astropy/wcs/wcs.py:1208-1276 WCS._array_converter [issue call]
astropy/wcs/wcs.py:2156-2161 WCS.wcs_world2pix [linked]
Also check astropy/wcs/wcs.py:1149-1177 WCS._denormalize_sky [issue call]
Also check astropy/wcs/wcs.py:1179-1206 WCS._normalize_sky [issue call]
~~~

### django__django-10914

~~~text
django/core/files/uploadedfile.py:59-62 TemporaryUploadedFile.__init__ [lex]
django/http/multipartparser.py:49-98 MultiPartParser.__init__ [lex]
django/core/files/uploadhandler.py:156-163 MemoryFileUploadHandler.handle_raw_input [lex]
Also check django/http/multipartparser.py:100-283 MultiPartParser.parse [alternative]
Also check django/http/multipartparser.py:285-294 MultiPartParser.handle_file_complete [alternative]
~~~

### django__django-11742

~~~text
django/db/models/base.py:1746-1816 Model._check_long_column_names [lex]
django/db/models/fields/__init__.py:954-958 CharField.check [lite]
django/db/models/fields/files.py:309-317 FileField.save_form_data [lite]
Also check django/db/models/enums.py:61-63 Choices [Lite]
Also check django/db/models/base.py:1241-1269 Model.check [linked]
~~~

### django__django-13551

~~~text
django/contrib/auth/tokens.py:79-97 PasswordResetTokenGenerator._make_hash_value [API]
django/contrib/auth/forms.py:275-291 PasswordResetForm.get_users [linked]
django/contrib/auth/tokens.py:23-28 PasswordResetTokenGenerator.make_token [lex]
Also check django/contrib/auth/base_user.py:129-141 AbstractBaseUser.get_session_auth_hash [issue call]
Also check django/contrib/auth/tokens.py:64-77 PasswordResetTokenGenerator._make_token_with_timestamp [linked]
~~~

### django__django-13590

~~~text
django/db/models/sql/query.py:1072-1084 Query.resolve_lookup_value [lex]
django/template/defaulttags.py:1328-1391 url [lex]
django/core/management/base.py:275-321 BaseCommand.create_parser [lex]
Also check django/db/models/sql/query.py:1214-1359 Query.build_filter [linked]
Also check django/core/management/base.py:337-371 BaseCommand.run_from_argv [linked]
~~~

### django__django-14411

~~~text
django/contrib/auth/forms.py:37-51 ReadOnlyPasswordHashWidget.get_context [lex]
django/contrib/admin/tests.py:126-137 AdminSeleniumTestCase.admin_login [lex]
django/contrib/admin/helpers.py:204-237 AdminReadonlyField.contents [lex]
Also check django/contrib/auth/forms.py:150-157 UserChangeForm.__init__ [Lite]
Also check django/forms/boundfield.py:133-168 BoundField.label_tag [alternative]
~~~

### django__django-15400

~~~text
django/utils/functional.py:307-313 LazyObject._setup [lex]
django/utils/functional.py:87-212 lazy [lex]
django/utils/functional.py:405-406 SimpleLazyObject._setup [lite]
Also check django/utils/functional.py:263-269 new_method_proxy [issue call]
Also check django/utils/functional.py:426-433 SimpleLazyObject.__deepcopy__ [linked]
~~~

### django__django-15902

~~~text
django/template/defaulttags.py:70-89 CsrfTokenNode.render [lex]
django/template/base.py:1027-1034 TextNode.render_annotated [lex]
django/forms/renderers.py:27-29 BaseRenderer.render [lite]
Also check django/forms/formsets.py:522-523 BaseFormSet.template_name [Lite]
Also check django/forms/formsets.py:145-167 BaseFormSet.management_form [linked]
~~~

### django__django-16046

~~~text
django/contrib/gis/gdal/feature.py:31-46 Feature.__getitem__ [lex]
django/contrib/gis/gdal/geometries.py:562-577 LineString.__getitem__ [lex]
django/utils/numberformat.py:7-104 format [lex]
Also check django/contrib/gis/gdal/feature.py:115-120 Feature.index [linked]
Also check django/contrib/gis/gdal/geometries.py:669-679 GeometryCollection.__getitem__ [alternative]
~~~

### matplotlib__matplotlib-22711

~~~text
lib/matplotlib/widgets.py:603-778 RangeSlider.__init__ [constructor]
lib/matplotlib/widgets.py:888-919 RangeSlider.set_val [lex]
lib/matplotlib/pyplot.py:1319-1456 subplots [lex]
Also check lib/matplotlib/cbook/__init__.py:551-570 flatten [issue call]
Also check lib/matplotlib/figure.py:511-621 FigureBase.add_axes [issue call]
~~~

### matplotlib__matplotlib-23563

~~~text
lib/mpl_toolkits/mplot3d/art3d.py:213-218 Line3D.draw [frame]
lib/matplotlib/image.py:113-157 _draw_list_compositing_images [frame]
lib/matplotlib/backends/backend_agg.py:400-411 FigureCanvasAgg.draw [API]
Also check lib/mpl_toolkits/mplot3d/axes3d.py:735-788 Axes3D.view_init [issue call]
Also check lib/matplotlib/transforms.py:374-377 BboxBase.size [issue call]
~~~

### matplotlib__matplotlib-25498

~~~text
lib/matplotlib/colorbar.py:1065-1116 Colorbar._process_values [frame]
lib/matplotlib/colorbar.py:493-519 Colorbar.update_normal [issue call]
lib/matplotlib/colorbar.py:282-441 Colorbar.__init__ [frame]
Also check lib/matplotlib/colorbar.py:646-738 Colorbar._do_extends [Hybrid]
Also check lib/matplotlib/colorbar.py:964-989 Colorbar.set_label [Hybrid]
~~~

### mwaskom__seaborn-3190

~~~text
seaborn/_core/plot.py:1171-1293 Plotter._setup_scales [API]
seaborn/_core/plot.py:823-857 Plot._plot [API]
seaborn/_core/scales.py:322-392 ContinuousBase._setup [API]
Also check seaborn/_core/plot.py:1080-1132 Plotter._compute_stats [issue call]
Also check seaborn/_core/scales.py:132-140 Scale._identity [issue call]
~~~

### pallets__flask-5063

~~~text
src/flask/app.py:367-520 Flask.__init__ [lex]
src/flask/app.py:786-907 Flask.run [lex]
src/flask/cli.py:654-712 load_dotenv [lex]
Also check src/flask/blueprints.py:271-405 Blueprint.register [Lite]
Also check src/flask/app.py:1020-1076 Flask.add_url_rule [linked]
~~~

### psf__requests-2148

~~~text
requests/models.py:715-750 Response.text [frame]
requests/packages/urllib3/response.py:140-234 HTTPResponse.read [frame]
requests/packages/urllib3/response.py:236-256 HTTPResponse.stream [frame]
Also check requests/models.py:623-663 Response.iter_content [issue call]
Also check requests/packages/urllib3/contrib/pyopenssl.py:171-187 WrappedSocket.recv [issue call]
~~~

### pydata__xarray-4094

~~~text
xarray/util/print_versions.py:80-156 show_versions [issue call]
xarray/core/dataarray.py:1901-1967 DataArray.to_unstacked_dataset [issue call]
xarray/core/dataset.py:3370-3488 Dataset.to_stacked_array [issue call]
Also check xarray/core/dataarray.py:1846-1899 DataArray.unstack [Lite]
Also check xarray/core/dataset.py:5831-6007 Dataset.polyfit [linked]
~~~

### pylint-dev__pylint-7228

~~~text
pylint/config/config_initialization.py:20-115 _config_initialization [frame]
pylint/lint/run.py:113-232 Run.__init__ [frame]
pylint/config/arguments_manager.py:253-263 _ArgumentsManager._parse_configuration_file [frame]
Also check pylint/config/arguments_manager.py:171-247 _ArgumentsManager._add_parser_option [Hybrid]
Also check pylint/__init__.py:27-37 run_pylint [issue call]
~~~

### pytest-dev__pytest-11143

~~~text
src/_pytest/python.py:536-577 Module._inject_setup_module_fixture [frame]
src/_pytest/python.py:613-658 Module._importtestmodule [frame]
src/_pytest/assertion/rewrite.py:660-742 AssertionRewriter.run [frame]
Also check src/_pytest/assertion/rewrite.py:346-392 _read_pyc [Hybrid]
Also check src/_pytest/runner.py:319-359 CallInfo.from_call [issue call]
~~~

### pytest-dev__pytest-7432

~~~text
src/_pytest/skipping.py:261-305 pytest_runtest_makereport [name]
src/_pytest/skipping.py:233-244 pytest_runtest_setup [frame]
src/_pytest/outcomes.py:123-143 skip [lex]
Also check src/_pytest/skipping.py:159-187 evaluate_skip_marks [linked]
Also check src/_pytest/skipping.py:200-222 evaluate_xfail_marks [linked]
~~~

### scikit-learn__scikit-learn-10949

~~~text
sklearn/utils/validation.py:354-584 check_array [issue call]
sklearn/utils/validation.py:610-738 check_X_y [lex]
sklearn/utils/estimator_checks.py:518-538 check_sample_weights_pandas_series [lex]
Also check sklearn/utils/validation.py:741-767 column_or_1d [linked]
Also check sklearn/utils/validation.py:256-344 _ensure_sparse_format [linked]
~~~

### scikit-learn__scikit-learn-13142

~~~text
sklearn/mixture/gaussian_mixture.py:588-602 GaussianMixture.__init__ [constructor]
sklearn/setup.py:8-85 configuration [lex]
sklearn/utils/_show_versions.py:71-96 _get_blas_info [lex]
Also check sklearn/utils/_show_versions.py:99-116 show_versions [linked]
Also check sklearn/_build_utils/__init__.py:19-40 get_blas_info [alternative]
~~~

### scikit-learn__scikit-learn-15512

~~~text
sklearn/cluster/_affinity_propagation.py:352-394 AffinityPropagation.fit [lex]
sklearn/cluster/_affinity_propagation.py:33-231 affinity_propagation [lex]
sklearn/cluster/_affinity_propagation.py:336-346 AffinityPropagation.__init__ [constructor]
Also check sklearn/cluster/_affinity_propagation.py:19-30 _equal_similarities_and_preferences [linked]
Also check sklearn/cluster/_k_means.py:820-982 KMeans.fit [alternative]
~~~

### sphinx-doc__sphinx-7738

~~~text
doc/usage/extensions/example_google.py:197-224 ExampleClass.__init__ [lex]
doc/usage/extensions/example_numpy.py:245-277 ExampleClass.__init__ [lex]
doc/usage/extensions/example_google.py:261-275 ExampleClass.__special__ [lex]
Also check doc/usage/extensions/example_numpy.py:320-334 ExampleClass.__special__ [alternative]
Also check doc/usage/extensions/example_google.py:280-293 ExampleClass._private [alternative]
~~~

### sphinx-doc__sphinx-7975

~~~text
sphinx/environment/adapters/indexentries.py:32-176 IndexEntries.create_index [lex]
sphinx/domains/__init__.py:101-152 Index.generate [lex]
sphinx/builders/html/__init__.py:658-685 StandaloneHTMLBuilder.write_genindex [lex]
Also check sphinx/builders/html/__init__.py:953-1038 StandaloneHTMLBuilder.handle_page [linked]
Also check sphinx/builders/html/__init__.py:626-632 StandaloneHTMLBuilder.gen_indices [linked]
~~~

### sympy__sympy-14317

~~~text
sympy/printing/latex.py:2167-2300 latex [issue call]
sympy/interactive/printing.py:250-435 init_printing [lex]
sympy/interactive/session.py:312-476 init_session [lex]
Also check sympy/printing/pretty/pretty.py:2292-2307 pretty [issue call]
Also check sympy/printing/pretty/stringpict.py:105-109 stringPict.left [issue call]
~~~

### sympy__sympy-16281

~~~text
sympy/concrete/products.py:328-385 Product.is_convergent [lite]
sympy/concrete/products.py:471-507 product [lex]
sympy/simplify/simplify.py:381-639 simplify [lex]
Also check sympy/concrete/products.py:387-468 Product.reverse_order [linked]
Also check sympy/concrete/products.py:207-225 Product.doit [linked]
~~~

### sympy__sympy-16988

~~~text
sympy/solvers/solveset.py:2247-2777 substitution [lex]
sympy/sets/sets.py:1316-1380 Intersection._handle_finite_sets [linked]
sympy/functions/elementary/piecewise.py:153-308 Piecewise.eval [linked]
Also check sympy/sets/sets.py:1444-1499 EmptySet [issue call]
Also check sympy/solvers/solvers.py:3216-3590 unrad [Lite]
~~~

### sympy__sympy-18835

~~~text
sympy/core/sympify.py:92-411 sympify [lex]
sympy/printing/preview.py:24-338 preview [lex]
sympy/utilities/iterables.py:2088-2124 uniq [issue call]
Also check sympy/utilities/iterables.py:305-325 multiset [issue call]
Also check sympy/utilities/iterables.py:2304-2346 necklaces [linked]
~~~

### sympy__sympy-21171

~~~text
sympy/printing/printer.py:289-291 Printer.doprint [API]
sympy/printing/latex.py:498-611 LatexPrinter._print_Mul [lex]
sympy/physics/continuum_mechanics/beam.py:340-399 Beam.apply_support [lex]
Also check sympy/printing/latex.py:2746-2949 latex [issue call]
Also check sympy/printing/latex.py:328-340 LatexPrinter._needs_add_brackets [issue call]
~~~

### sympy__sympy-23262

~~~text
sympy/utilities/lambdify.py:182-923 lambdify [lex]
sympy/core/sympify.py:102-500 sympify [lex]
sympy/printing/julia.py:492-626 julia_code [lex]
Also check sympy/utilities/lambdify.py:1281-1346 _imp_namespace [linked]
Also check sympy/utilities/lambdify.py:119-173 _import [linked]
~~~
