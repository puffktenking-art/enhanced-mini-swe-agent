# 4.2 Hybrid V2 · dev

共 23 道题，涉及 6 个仓库。21 道可按已有函数评分。路径、限定名和起始行匹配任一参考改动函数即算命中。其余题只计入长度和耗时。首轮可见统计导航正文中的明确地址，含补充项。V1 历史完整源码不按短地址计分。Token 以离线 o200k_base 估算。没有调用模型或判定补丁。

|版本|函数 Top 1|Top 3|Top 8|首轮可见|文件 Top 3|MRR@3|平均 Token|
|---|---:|---:|---:|---:|---:|---:|---:|
|V1|10/21|14/21|16/21|—|17/21|0.571|11222.5|
|Lite|10/21|15/21|16/21|15/21|15/21|0.579|81.3|
|Hybrid|15/21|18/21|18/21|18/21|19/21|0.778|54.6|
|Hybrid V2|15/21|18/21|18/21|18/21|19/21|0.770|98.2|

## 逐题排名

— 表示前八未命中，N/A 表示无可映射函数。

|题目|V1|Lite|Hybrid|V2|V2 首轮可见|V2 Token|
|---|---:|---:|---:|---:|---|---:|
|marshmallow-code__marshmallow-1343|2|2|2|2|前三|97|
|marshmallow-code__marshmallow-1359|5|2|1|1|前三|106|
|pvlib__pvlib-python-1072|1|1|1|1|前三|92|
|pvlib__pvlib-python-1154|1|1|1|1|前三|92|
|pvlib__pvlib-python-1606|1|1|1|1|前三|95|
|pvlib__pvlib-python-1707|1|1|1|1|前三|80|
|pvlib__pvlib-python-1854|4|1|1|1|前三|94|
|pydicom__pydicom-1139|N/A|N/A|N/A|N/A|N/A|91|
|pydicom__pydicom-1256|1|3|1|1|前三|100|
|pydicom__pydicom-1413|—|—|1|1|前三|91|
|pydicom__pydicom-1694|1|1|1|1|前三|93|
|pydicom__pydicom-901|1|3|1|1|前三|105|
|pylint-dev__astroid-1196|1|1|1|1|前三|97|
|pylint-dev__astroid-1268|N/A|N/A|N/A|N/A|N/A|98|
|pylint-dev__astroid-1333|—|—|—|—|未出现|86|
|pylint-dev__astroid-1866|1|1|1|1|前三|95|
|pylint-dev__astroid-1978|2|2|1|1|前三|94|
|pyvista__pyvista-4315|—|—|2|3|前三|95|
|sqlfluff__sqlfluff-1517|2|4|3|3|前三|96|
|sqlfluff__sqlfluff-1625|1|1|1|1|前三|126|
|sqlfluff__sqlfluff-1733|—|—|—|—|未出现|114|
|sqlfluff__sqlfluff-1763|—|—|—|—|未出现|120|
|sqlfluff__sqlfluff-2419|2|1|1|1|前三|102|

检索代码指纹 \`c44444d85b20819bb4cd3152f0141cc92f526bed6d387c9e00cd05f0d1638af9\`。V2 在共用候选之后平均增加 0.029 秒。

## V2 首轮导航正文

### marshmallow-code__marshmallow-1343

~~~text
src/marshmallow/schema.py:633-713 BaseSchema._do_load [frame]
src/marshmallow/schema.py:863-905 BaseSchema._invoke_field_validators [frame]
src/marshmallow/fields.py:461-468 Nested._deserialize [frame]
Also check src/marshmallow/fields.py:587-609 String [issue call]
Also check src/marshmallow/decorators.py:64-69 validates [issue call]
~~~

### marshmallow-code__marshmallow-1359

~~~text
src/marshmallow/fields.py:1113-1119 DateTime._bind_to_schema [frame]
src/marshmallow/fields.py:633-639 List._bind_to_schema [frame]
src/marshmallow/schema.py:353-398 BaseSchema.__init__ [frame]
Also check src/marshmallow/schema.py:880-948 BaseSchema._init_fields [issue call]
Also check src/marshmallow/schema.py:957-979 BaseSchema._bind_field [issue call]
~~~

### pvlib__pvlib-python-1072

~~~text
pvlib/temperature.py:477-659 fuentes [frame]
pvlib/iotools/crn.py:43-121 read_crn [lex]
pvlib/solarposition.py:387-467 sun_rise_set_transit_spa [lex]
Also check benchmarks/benchmarks/temperature.py:49-51 Fuentes.time_fuentes [Lite]
Also check pvlib/solarposition.py:246-273 _spa_python_import [linked]
~~~

### pvlib__pvlib-python-1154

~~~text
pvlib/irradiance.py:793-894 reindl [issue call]
pvlib/clearsky.py:18-143 ineichen [lex]
pvlib/irradiance.py:370-438 get_sky_diffuse [linked]
Also check pvlib/irradiance.py:2803-2871 dni [alternative]
Also check pvlib/irradiance.py:1669-1761 dirindex [alternative]
~~~

### pvlib__pvlib-python-1606

~~~text
pvlib/tools.py:302-393 _golden_sect_DataFrame [frame]
pvlib/pvsystem.py:2708-2898 singlediode [frame]
pvlib/pvsystem.py:2295-2396 retrieve_sam [issue call]
Also check pvlib/singlediode.py:633-679 _lambertw [Hybrid]
Also check pvlib/modelchain.py:1748-1817 ModelChain.run_model [issue call]
~~~

### pvlib__pvlib-python-1707

~~~text
pvlib/iam.py:94-218 physical [issue call]
pvlib/iam.py:776-826 schlick [lex]
pvlib/iam.py:27-91 ashrae [lex]
Also check pvlib/iam.py:633-773 marion_integrate [alternative]
Also check pvlib/pvsystem.py:406-435 PVSystem.get_iam [alternative]
~~~

### pvlib__pvlib-python-1854

~~~text
pvlib/pvsystem.py:194-243 PVSystem.__init__ [constructor]
pvlib/pvsystem.py:945-983 Array.__init__ [constructor]
pvlib/pvsystem.py:744-813 PVSystem.get_ac [lex]
Also check pvlib/pvsystem.py:1361-1394 FixedMount [issue call]
Also check pvlib/pvsystem.py:995-1008 Array._infer_temperature_model_params [linked]
~~~

### pydicom__pydicom-1139

~~~text
pydicom/dataset.py:1446-1508 Dataset.decompress [lex]
pydicom/util/codify.py:284-363 main [lex]
pydicom/valuerep.py:609-827 PersonName [name~]
Also check pydicom/util/codify.py:236-281 code_file [linked]
Also check pydicom/valuerep.py:759-785 PersonName.decode [linked]
~~~

### pydicom__pydicom-1256

~~~text
pydicom/jsonrep.py:189-232 JsonDataElementConverter.get_sequence_item [frame]
pydicom/dataset.py:2225-2274 Dataset.from_json [lex]
pydicom/jsonrep.py:110-158 JsonDataElementConverter.get_element_values [lex]
Also check pydicom/dataelem.py:373-415 DataElement.to_json [linked]
Also check pydicom/jsonrep.py:160-187 JsonDataElementConverter.get_regular_element_value [linked]
~~~

### pydicom__pydicom-1413

~~~text
pydicom/dataelem.py:434-449 DataElement.value [options]
pydicom/util/codify.py:140-222 code_sequence [lex]
pydicom/dataelem.py:496-515 DataElement._convert_value [linked]
Also check pydicom/dataset.py:2037-2052 Dataset.save_as [issue call]
Also check pydicom/util/codify.py:225-270 code_dataset [linked]
~~~

### pydicom__pydicom-1694

~~~text
pydicom/dataset.py:2460-2506 Dataset.to_json_dict [API]
pydicom/dataset.py:853-948 Dataset.__getitem__ [frame]
pydicom/values.py:710-802 convert_value [frame]
Also check pydicom/dataelem.py:786-892 DataElement_from_raw [issue call]
Also check pydicom/valuerep.py:1333-1368 MultiString [issue call]
~~~

### pydicom__pydicom-901

~~~text
pydicom/config.py:113-128 debug [lex]
pydicom/pixel_data_handlers/pillow_handler.py:83-219 get_pixeldata [lex]
pydicom/dicomdir.py:59-101 DicomDir.parse_records [lex]
Also check pydicom/pixel_data_handlers/pillow_handler.py:78-80 should_change_PhotometricInterpretation_to_RGB [linked]
Also check pydicom/pixel_data_handlers/jpeg_ls_handler.py:63-146 get_pixeldata [alternative]
~~~

### pylint-dev__astroid-1196

~~~text
astroid/nodes/node_classes.py:2349-2374 Dict.getitem [API]
astroid/nodes/node_classes.py:2248-2279 Dict.__init__ [frame]
astroid/nodes/node_classes.py:1942-1976 Const.getitem [frame]
Also check astroid/exceptions.py:238-239 AstroidIndexError [Lite]
Also check astroid/nodes/node_classes.py:3409-3415 List.getitem [alternative]
~~~

### pylint-dev__astroid-1268

~~~text
astroid/nodes/as_string.py:54-56 AsStringVisitor.__call__ [frame]
astroid/nodes/node_ng.py:218-221 NodeNG.accept [frame]
astroid/nodes/node_ng.py:607-609 NodeNG.as_string [frame]
Also check astroid/nodes/node_classes.py:4328-4329 Unknown.qname [Lite]
Also check astroid/nodes/as_string.py:51-52 AsStringVisitor.__init__ [alternative]
~~~

### pylint-dev__astroid-1333

~~~text
astroid/modutils.py:401-459 get_module_part [lex]
astroid/builder.py:115-151 AstroidBuilder.file_build [lex]
astroid/builder.py:178-207 AstroidBuilder._data_build [linked]
Also check astroid/builder.py:87-113 AstroidBuilder.module_build [linked]
Also check astroid/builder.py:52-58 open_source_file [linked]
~~~

### pylint-dev__astroid-1866

~~~text
astroid/brain/brain_builtin_inference.py:927-961 _infer_str_format_call [frame]
astroid/nodes/node_ng.py:138-194 NodeNG.infer [frame]
astroid/inference_tip.py:32-47 _inference_tip_cached [frame]
Also check astroid/inference_tip.py:50-90 inference_tip [linked]
Also check astroid/nodes/node_ng.py:602-610 NodeNG.inferred [linked]
~~~

### pylint-dev__astroid-1978

~~~text
astroid/raw_building.py:443-480 InspectBuilder.imported_member [frame]
astroid/nodes/node_classes.py:3189-3216 If.is_sys_guard [lex]
astroid/raw_building.py:380-441 InspectBuilder.object_build [lite]
Also check astroid/raw_building.py:75-80 attach_import_node [linked]
Also check astroid/raw_building.py:493-576 _astroid_bootstrapping [linked]
~~~

### pyvista__pyvista-4315

~~~text
pyvista/examples/downloads.py:2497-2562 download_kitchen [lex]
pyvista/core/pointset.py:1602-1642 UnstructuredGrid.cells_dict [lex]
pyvista/core/grid.py:126-156 RectilinearGrid.__init__ [constructor]
Also check pyvista/utilities/errors.py:276-384 Report [Lite]
Also check pyvista/core/grid.py:170-216 RectilinearGrid._from_arrays [linked]
~~~

### sqlfluff__sqlfluff-1517

~~~text
src/sqlfluff/cli/commands.py:307-412 lint [frame]
src/sqlfluff/core/parser/segments/base.py:752-872 BaseSegment.parse [frame]
src/sqlfluff/core/parser/helpers.py:21-35 check_still_complete [frame]
Also check src/sqlfluff/core/linter/linter.py:783-792 Linter.lint_string_wrapped [issue call]
Also check setup.py:25-29 read [issue call]
~~~

### sqlfluff__sqlfluff-1625

~~~text
src/sqlfluff/rules/L031.py:149-219 Rule_L031._lint_aliases_in_join [lex]
src/sqlfluff/rules/L028.py:47-97 Rule_L028._lint_references_and_aliases [lex]
src/sqlfluff/rules/L020.py:52-84 Rule_L020._lint_references_and_aliases [lex]
Also check src/sqlfluff/rules/L031.py:49-103 Rule_L031._eval [linked]
Also check src/sqlfluff/rules/L031.py:114-147 Rule_L031._filter_table_expressions [linked]
~~~

### sqlfluff__sqlfluff-1733

~~~text
src/sqlfluff/rules/L018.py:42-151 Rule_L018._eval [lex]
src/sqlfluff/rules/L003.py:430-785 Rule_L003._process_current_line [lex]
src/sqlfluff/rules/L022.py:40-194 Rule_L022._eval [lex]
Also check src/sqlfluff/rules/L044.py:78-127 Rule_L044._analyze_result_columns [alternative]
Also check src/sqlfluff/rules/L003.py:324-428 Rule_L003._eval [alternative]
~~~

### sqlfluff__sqlfluff-1763

~~~text
src/sqlfluff/rules/L022.py:40-194 Rule_L022._eval [lex]
src/sqlfluff/core/templaters/jinja.py:175-302 JinjaTemplater.process [lex]
src/sqlfluff/rules/L018.py:42-151 Rule_L018._eval [lex]
Also check src/sqlfluff/core/parser/grammar/base.py:860-870 Ref.keyword [issue call]
Also check src/sqlfluff/core/templaters/jinja.py:121-145 JinjaTemplater._generate_dbt_builtins [linked]
~~~

### sqlfluff__sqlfluff-2419

~~~text
src/sqlfluff/rules/L060.py:40-62 Rule_L060._eval [options]
src/sqlfluff/core/rules/base.py:848-896 RuleSet.register [lex]
src/sqlfluff/cli/commands.py:171-279 core_options [lex]
Also check src/sqlfluff/core/rules/base.py:479-628 BaseRule.crawl [alternative]
Also check src/sqlfluff/core/errors.py:164-174 SQLLintError.__init__ [alternative]
~~~
