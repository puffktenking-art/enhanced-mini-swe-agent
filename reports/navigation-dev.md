# B 4.2 · 模型调用前的定位对比

Original 为原 4.2 V1 的前八项完整上下文，Lite 为当前 B 的前三项和附加线索，Hybrid 在本地融合排序，只显示前三项。Hit@K 要求至少一个已有函数的路径、限定名和起始行均匹配。标签由原修复改动映射到修复前源码，仅在评分时使用。无可映射函数的题仅计入长度与耗时。Top 8 衡量内部候选，不能视为前三项展示命中。长度用本地 o200k_base 估计，只计检索正文，不代表 DeepSeek 实付费用。耗时不含构建公共索引。

|数据|版本|Top 1|Top 3|Top 8|MRR@3|平均 Token|平均检索秒数|
|---|---|---:|---:|---:|---:|---:|---:|
|dev10|Original|4/9|6/9|7/9|0.556|11264.5|—|
|dev10|Lite|2/9|7/9|7/9|0.463|85.6|0.2|
|dev10|Hybrid|7/9|8/9|8/9|0.833|54.0|0.68|
|dev13|Original|6/12|8/12|9/12|0.583|11190.2|—|
|dev13|Lite|8/12|8/12|9/12|0.667|77.9|0.34|
|dev13|Hybrid|8/12|10/12|10/12|0.736|55.1|0.82|
|Dev|Original|10/21|14/21|16/21|0.571|11222.5|—|
|Dev|Lite|10/21|15/21|16/21|0.579|81.3|0.28|
|Dev|Hybrid|15/21|18/21|18/21|0.778|54.6|0.76|

## 相对 Lite 的变化

- marshmallow-code__marshmallow-1359　2 → 1
- pydicom__pydicom-1256　3 → 1
- pydicom__pydicom-1413　前八外 → 1
- pydicom__pydicom-901　3 → 1
- pylint-dev__astroid-1978　2 → 1
- pyvista__pyvista-4315　前八外 → 2
- sqlfluff__sqlfluff-1517　4 → 3

## 每题首个目标函数的排名

— 表示前八项未命中，N/A 表示没有可映射函数。

|题目|Original|Lite|Hybrid|Hybrid Token|
|---|---:|---:|---:|---:|
|marshmallow-code__marshmallow-1343|2|2|2|58|
|marshmallow-code__marshmallow-1359|5|2|1|62|
|pvlib__pvlib-python-1072|1|1|1|52|
|pvlib__pvlib-python-1154|1|1|1|50|
|pvlib__pvlib-python-1606|1|1|1|53|
|pvlib__pvlib-python-1707|1|1|1|41|
|pvlib__pvlib-python-1854|4|1|1|50|
|pydicom__pydicom-1139|N/A|N/A|N/A|49|
|pydicom__pydicom-1256|1|3|1|58|
|pydicom__pydicom-1413|—|—|1|51|
|pydicom__pydicom-1694|1|1|1|51|
|pydicom__pydicom-901|1|3|1|53|
|pylint-dev__astroid-1196|1|1|1|55|
|pylint-dev__astroid-1268|N/A|N/A|N/A|55|
|pylint-dev__astroid-1333|—|—|—|48|
|pylint-dev__astroid-1866|1|1|1|58|
|pylint-dev__astroid-1978|2|2|1|55|
|pyvista__pyvista-4315|—|—|2|51|
|sqlfluff__sqlfluff-1517|2|4|3|56|
|sqlfluff__sqlfluff-1625|1|1|1|70|
|sqlfluff__sqlfluff-1733|—|—|—|57|
|sqlfluff__sqlfluff-1763|—|—|—|64|
|sqlfluff__sqlfluff-2419|2|1|1|59|

## 首次提供给模型的位置

以下为 Hybrid 首轮导航正文。frame 表示报错栈，API 表示题目提及的方法名，constructor 表示构造函数，options 表示不同输入对应的分支判断，name 和 name~ 表示名称匹配及近似匹配，lex 和 lite 表示检索排序。这些位置供模型核查。离线结果不衡量最终修复率。

### marshmallow-code__marshmallow-1343

~~~text
src/marshmallow/schema.py:633-713 BaseSchema._do_load [frame]
src/marshmallow/schema.py:863-905 BaseSchema._invoke_field_validators [frame]
src/marshmallow/fields.py:461-468 Nested._deserialize [frame]
~~~

### marshmallow-code__marshmallow-1359

~~~text
src/marshmallow/fields.py:1113-1119 DateTime._bind_to_schema [frame]
src/marshmallow/fields.py:633-639 List._bind_to_schema [frame]
src/marshmallow/schema.py:353-398 BaseSchema.__init__ [frame]
~~~

### pvlib__pvlib-python-1072

~~~text
pvlib/temperature.py:477-659 fuentes [frame]
pvlib/iotools/crn.py:43-121 read_crn [lex]
pvlib/solarposition.py:387-467 sun_rise_set_transit_spa [lex]
~~~

### pvlib__pvlib-python-1154

~~~text
pvlib/irradiance.py:793-894 reindl [lex]
pvlib/clearsky.py:18-143 ineichen [lex]
pvlib/irradiance.py:2803-2871 dni [lex]
~~~

### pvlib__pvlib-python-1606

~~~text
pvlib/tools.py:302-393 _golden_sect_DataFrame [frame]
pvlib/pvsystem.py:2708-2898 singlediode [frame]
pvlib/singlediode.py:633-679 _lambertw [frame]
~~~

### pvlib__pvlib-python-1707

~~~text
pvlib/iam.py:94-218 physical [lex]
pvlib/iam.py:776-826 schlick [lex]
pvlib/iam.py:27-91 ashrae [lex]
~~~

### pvlib__pvlib-python-1854

~~~text
pvlib/pvsystem.py:194-243 PVSystem.__init__ [constructor]
pvlib/pvsystem.py:945-983 Array.__init__ [constructor]
pvlib/pvsystem.py:76-888 PVSystem [name]
~~~

### pydicom__pydicom-1139

~~~text
pydicom/valuerep.py:609-827 PersonName [name~]
pydicom/util/codify.py:284-363 main [lex]
pydicom/dataset.py:197-2168 Dataset [lex]
~~~

### pydicom__pydicom-1256

~~~text
pydicom/jsonrep.py:189-232 JsonDataElementConverter.get_sequence_item [frame]
pydicom/jsonrep.py:110-158 JsonDataElementConverter.get_element_values [lex]
pydicom/dataelem.py:284-371 DataElement.to_json_dict [lex]
~~~

### pydicom__pydicom-1413

~~~text
pydicom/dataelem.py:434-449 DataElement.value [options]
pydicom/util/codify.py:140-222 code_sequence [lex]
pydicom/util/codify.py:78-137 code_dataelem [lex]
~~~

### pydicom__pydicom-1694

~~~text
pydicom/dataset.py:2460-2506 Dataset.to_json_dict [API]
pydicom/dataset.py:853-948 Dataset.__getitem__ [frame]
pydicom/values.py:710-802 convert_value [frame]
~~~

### pydicom__pydicom-901

~~~text
pydicom/config.py:113-128 debug [lex]
pydicom/pixel_data_handlers/pillow_handler.py:83-219 get_pixeldata [lex]
pydicom/dicomdir.py:59-101 DicomDir.parse_records [lex]
~~~

### pylint-dev__astroid-1196

~~~text
astroid/nodes/node_classes.py:2349-2374 Dict.getitem [API]
astroid/nodes/node_classes.py:2248-2279 Dict.__init__ [frame]
astroid/exceptions.py:238-239 AstroidIndexError [name]
~~~

### pylint-dev__astroid-1268

~~~text
astroid/nodes/as_string.py:54-56 AsStringVisitor.__call__ [frame]
astroid/nodes/node_ng.py:218-221 NodeNG.accept [frame]
astroid/nodes/node_ng.py:607-609 NodeNG.as_string [frame]
~~~

### pylint-dev__astroid-1333

~~~text
astroid/modutils.py:401-459 get_module_part [lex]
astroid/builder.py:115-151 AstroidBuilder.file_build [lex]
astroid/__init__.py:1-170 <module> [lite]
~~~

### pylint-dev__astroid-1866

~~~text
astroid/brain/brain_builtin_inference.py:927-961 _infer_str_format_call [frame]
astroid/nodes/node_ng.py:138-194 NodeNG.infer [frame]
astroid/inference_tip.py:32-47 _inference_tip_cached [frame]
~~~

### pylint-dev__astroid-1978

~~~text
astroid/raw_building.py:443-480 InspectBuilder.imported_member [frame]
astroid/nodes/node_classes.py:3189-3216 If.is_sys_guard [lex]
astroid/raw_building.py:380-441 InspectBuilder.object_build [lite]
~~~

### pyvista__pyvista-4315

~~~text
pyvista/utilities/errors.py:276-384 Report [lex]
pyvista/core/grid.py:126-156 RectilinearGrid.__init__ [constructor]
pyvista/examples/downloads.py:2497-2562 download_kitchen [lex]
~~~

### sqlfluff__sqlfluff-1517

~~~text
src/sqlfluff/cli/commands.py:307-412 lint [frame]
src/sqlfluff/core/parser/segments/base.py:752-872 BaseSegment.parse [frame]
src/sqlfluff/core/parser/helpers.py:21-35 check_still_complete [frame]
~~~

### sqlfluff__sqlfluff-1625

~~~text
src/sqlfluff/rules/L031.py:149-219 Rule_L031._lint_aliases_in_join [lex]
src/sqlfluff/rules/L028.py:47-97 Rule_L028._lint_references_and_aliases [lex]
src/sqlfluff/rules/L020.py:9-117 Rule_L020 [lex]
~~~

### sqlfluff__sqlfluff-1733

~~~text
examples/01_basic_api_usage.py:1-50 <module> [lite]
src/sqlfluff/rules/L018.py:10-151 Rule_L018 [lex]
src/sqlfluff/rules/L018.py:42-151 Rule_L018._eval [lex]
~~~

### sqlfluff__sqlfluff-1763

~~~text
src/sqlfluff/rules/L022.py:40-194 Rule_L022._eval [lex]
src/sqlfluff/rules/L022.py:11-194 Rule_L022 [lex]
src/sqlfluff/core/templaters/jinja.py:175-302 JinjaTemplater.process [lex]
~~~

### sqlfluff__sqlfluff-2419

~~~text
src/sqlfluff/rules/L060.py:40-62 Rule_L060._eval [options]
src/sqlfluff/core/rules/base.py:848-896 RuleSet.register [lex]
src/sqlfluff/rules/L060.py:11-62 Rule_L060 [lex]
~~~
