# Test 20 脱敏轨迹

`test20-redacted.jsonl` 含旧版完整体 `ABC-Guide`、新版完整体 `ABC-Guide-Preview` 和旧版 B+C `BC-Guard` 在同一批 20 道 Test 题上的 60 条记录。每行对应一题和一个配置。`resolved` 来自独立 SWE-bench 判分。

轨迹保留消息顺序、角色、每条消息的字符数、工具名称、模型版本、代码版本、调用数、Token、费用、耗时、退出状态和补丁字节数。消息正文、shell 命令、工具输入和输出、模型推理内容及补丁正文均未导出。字符数是单条消息正文的字符计数，不包含工具参数。

要从本机私有运行目录重新生成：

~~~bash
python bench/scripts/export_public_traces.py "$DATA" "$DATA/reports/test20-six" docs/team/traces/test20-redacted.jsonl
~~~

输出文件必须不存在。命令只读取预测元数据、轨迹消息结构和已核验的配对报告，不修改源文件或再次运行模型。可用 SHA-256 核对发布文件。
