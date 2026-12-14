# A7-Lite 既有实验核查

费用为各轮的人民币估算。检查上限按容器执行次数统计，mini 使用独立执行器。各轮有重复题目，合计次数不代表独立样本数。

|运行目录|分组|检查上限|官方解出|模型请求|Token|费用|每解一题|
|---|---|---:|---:|---:|---:|---:|---:|
|[20261213-170926-575222-full](../runs/20261213-170926-575222-full/report.md)|v0|8|2/3|45|287,242|0.05213|0.02606|
|[20261213-203441-853370-full](../runs/20261213-203441-853370-full/report.md)|full|8|1/3|41|270,295|0.05464|0.05464|
|[20261213-204220-539730-full](../runs/20261213-204220-539730-full/report.md)|b|8|2/3|31|155,408|0.03714|0.01857|
|[20261213-204443-527887-full](../runs/20261213-204443-527887-full/report.md)|bc|8|2/3|40|233,635|0.04488|0.02244|
|[20261213-204708-256647-full](../runs/20261213-204708-256647-full/report.md)|abc|8|1/3|31|164,509|0.03369|0.03369|
|[20261213-211144-784659-full](../runs/20261213-211144-784659-full/report.md)|b|12|3/3|64|487,273|0.06330|0.02110|
|[20261213-211507-193418-full](../runs/20261213-211507-193418-full/report.md)|bc|12|2/3|44|312,816|0.05513|0.02757|
|[20261213-211746-649871-mini](../runs/20261213-211746-649871-mini/report.md)|mini-swe-agent|—|2/3|31|155,224|0.03924|0.01962|

## 本地定位复核

名次按路径和符号核对，标注指定行时同时核对行号。新增方法题允许类内命中，模块级题允许标注的模块或函数。只在评分阶段读取参考目标。

|Dev 题目|V0 名次|V1 名次|V1 首个相关文件名次|V1 前三项|
|---|---:|---:|---:|---|
|marshmallow-code__marshmallow-1343|1|2|2|Nested._deserialize, BaseSchema._invoke_field_validators, Unmarshaller.deserialize|
|marshmallow-code__marshmallow-1359|1|2|1|List._bind_to_schema, DateTime._bind_to_schema, BaseSchema.Meta|
|pydicom__pydicom-1139|225|66|22|module, Dataset.decompress, main|
|pydicom__pydicom-1256|67|3|1|JsonDataElementConverter.get_element_values, module, JsonDataElementConverter.get_sequence_item|
|pydicom__pydicom-1413|59|118|4|module, code_sequence, module|
|pydicom__pydicom-1694|1|1|1|Dataset.to_json_dict, Dataset.__getitem__, IS.__new__|
|pydicom__pydicom-901|1|1|1|module, module, debug|
|pylint-dev__astroid-1196|1|1|1|Dict.getitem, module, AstroidIndexError|
|pylint-dev__astroid-1333|118|58|5|module, module, module|
|pylint-dev__astroid-1978|3|2|1|InspectBuilder.object_build, InspectBuilder.imported_member, module|

V0   Top 1 命中 5/10，Top 3 命中 6/10，Top 8 命中 6/10

V1   Top 1 命中 3/10，Top 3 命中 7/10，Top 8 命中 7/10

## 已有快照与检查结果回放

只在原有快照上使用真实记录的同输入检查。缺失结果视为未知。原官方判分仅适用于原提交，回放不模拟修改建议之后的模型行为，不推断替代补丁能否通过。mini 无配对快照。

|时间|任务|旧自检|旧官方|原选择|按当前 Full 规则|回放自检|覆盖警告|
|---|---|---|---|---|---|---|---|
|170926|pydicom__pydicom-1694|FAILED|通过|v1|v1|FAILED|—|
|170926|marshmallow-code__marshmallow-1359|VERIFIED|未解|v1|v1|UNKNOWN|有|
|170926|pylint-dev__astroid-1196|UNKNOWN|通过|v1|v1|UNKNOWN|—|
|203441|pydicom__pydicom-1694|FAILED|通过|v1|v1|FAILED|—|
|203441|marshmallow-code__marshmallow-1359|FAILED|未解|v1|v1|FAILED|—|
|203441|pylint-dev__astroid-1196|FAILED|未解|v2|v1|FAILED|—|
|204220|pydicom__pydicom-1694|FAILED|通过|v1|v1|FAILED|—|
|204220|marshmallow-code__marshmallow-1359|VERIFIED|通过|v1|v1|VERIFIED|—|
|204220|pylint-dev__astroid-1196|UNKNOWN|未解|v2|v1|UNKNOWN|—|
|204443|pydicom__pydicom-1694|FAILED|通过|v1|v1|FAILED|—|
|204443|marshmallow-code__marshmallow-1359|VERIFIED|通过|v1|v1|VERIFIED|—|
|204443|pylint-dev__astroid-1196|UNKNOWN|未解|v1|v2|FAILED|—|
|204708|pydicom__pydicom-1694|FAILED|通过|v1|v1|FAILED|—|
|204708|marshmallow-code__marshmallow-1359|FAILED|未解|v1|v1|FAILED|—|
|204708|pylint-dev__astroid-1196|VERIFIED|未解|v2|v2|VERIFIED|—|
|211144|pydicom__pydicom-1694|FAILED|通过|v1|v1|FAILED|—|
|211144|marshmallow-code__marshmallow-1359|UNKNOWN|通过|v2|v2|VERIFIED|—|
|211144|pylint-dev__astroid-1196|FAILED|通过|v2|v2|FAILED|—|
|211507|pydicom__pydicom-1694|FAILED|通过|v1|v1|FAILED|—|
|211507|marshmallow-code__marshmallow-1359|FAILED|通过|v1|v1|FAILED|—|
|211507|pylint-dev__astroid-1196|UNKNOWN|未解|v2|v2|UNKNOWN|—|
