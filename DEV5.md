# 五道开发题的隔离对照实验

## P2.2-A 单独验证 Issue 理解

在 PowerShell 先预览上轮失败的三道题。预览只读题面和本地仓库，不调用模型。

~~~powershell
Set-Location D:\projects\nlp\A7-Lite
.\dev5.ps1 P22A -Focus
~~~

确认摘要后运行 `.\dev5.ps1 P22A -Focus -Live`，依次处理 pydicom-1139、astroid-1333 和 astroid-1978，付费生成补丁并自动用 Docker 判分。若要直接跑完整五题，改用 `.\dev5.ps1 P22A -Live`。两个命令分别启动独立实验，先跑三题再跑五题会重复支付前三个选中任务的费用。

P2.2-A 在 P2.1 上只增加 a_lite，用带有题面行号的简短提示替换旧摘要。Goal 是解析出的请求，Inferred 是规则推断，Unconfirmed 表示未确认，Check 是测试建议。脚本不直接运行题面里的代码。Hybrid V2 排名、测试推荐、验证、工具和提交逻辑都保持不变。

每组结束后查看终端打印的 report.md。报告在判分后自动匹配 P2.1 的 20261214-165143-164752-full 同题结果，不用再跑基线。通过列的 1 表示官方通过，0 表示未解。费用变化为新版减旧版。每题的 events.jsonl 中可以搜索 a_lite 查看实际附加的摘要。三题均按上轮失败结果选取，只用于排查能否救回失分题。需要完整五题检查是否引入退步。

## 其他对照组

在 VS Code 的 PowerShell 终端运行。入口使用 D 盘的 nlp 环境。题目和顺序固定为 pydicom-1139、1256，marshmallow-1343，astroid-1333、1978。需要已有的仓库、Docker 镜像及 WSL docker-d。

建议先运行 Mini，再运行 P21。比较两组的官方通过数和统一高峰费率总额。前者增加、后者不增，才达到这批题的目标。若想单独衡量这次验证改动，再跑 P2。要单独衡量初始定位提示，再跑 P0。五题都是开发题，不能据此推断陌生题的表现。

旧环境能读到后续修复提交。新实验用临时挂载遮住镜像的 Git 历史，按题目核对源码树，只在容器中生成一个独立提交。主机仓库与官方判分器不变。比较时两组都应显示 `base-tree-only-v1`，避免混用旧结果。

~~~powershell
Set-Location D:\projects\nlp\A7-Lite
.\dev5.ps1 Mini
.\dev5.ps1 P21
~~~

不加 `-Live` 仅做预检查。以下每条命令都会**付费调用 DeepSeek Flash** 并在成功后用 Docker 自动判分。一次选一条，按需要运行。配置为每题 40 步，1 元预算，每批 5 元预算，P1–P4 每题最多 12 次容器检查。P0 保持 mini 原生工具限制。不要重复运行已完成的付费组来获取报告。

|阶段|单独启动一组|对照方式|
|---|---|---|
|Mini| `.\dev5.ps1 Mini -Live` |原版 mini 主循环，使用隔离环境|
|P2.1| `.\dev5.ps1 P21 -Live` |主实验。保留 P2 的 Hybrid V2，改进复现判断和提示，压缩重复结果，保留模型提交的非空补丁|
|P0| `.\dev5.ps1 P0 -Live` |只在 mini 初始用户消息中增加 Hybrid V2 提示。自动匹配最近一组同题隔离 Mini 报告|
|P1| `.\dev5.ps1 P1 -Live` |用 v2-diff 加 manual。保留旧差分逻辑，提示模型由它主动提交，纠正旧提示里的自动提交说法|
|P2| `.\dev5.ps1 P2 -Live` |P1 加 behavior。提取实际和预期行为，最多推荐一个仓库测试，标记仅检查方法存在或宽泛屏蔽错误的弱证据|
|P3| `.\dev5.ps1 P3 -Live` |P2 加 reconcile。原版复现单独记录，按补丁哈希识别冲突，选择有证据的候选|
|P4| `.\dev5.ps1 P4 -Live` |P3 加 refocus。保留首轮排序，在出现补丁失败或回归时，用报错栈或复现代码的调用关系查找未读函数|

P2.1 与 P2 使用同一个 A7-Lite 主循环，都不启用 P3、P4、自动提交、Embedding 或评审模型。P2.1 只在题面和报错的异常类型、操作、类型名及项目来源一致时，重新接纳部分被误拒的 Python 操作。原版复现标为 REPRODUCED，补丁仍失败标为 PATCH_FAILURE。局部验证通过也要看独立判分。重复检查只缩短发给模型的相同内容，原始检查保存在日志里。

## 如何看结果

每组执行结束都会打印本次准确目录。打开 `runs/<本次目录名>/report.md`，查看独立判分、目标测试通过数、原有测试保持数和费用。P0 还会生成 `mini-comparison.md`，核对模型、预算、仓库和初始消息。P1–P4 的报告会标识阶段和统一高峰费用。若终端显示环境异常或待判分，先核对容器与判分日志。

若只生成补丁，在命令后加 `-SkipGrade`。若生成已完成但独立判分中断，使用终端打印的 `.\a7.ps1 grade -RunName 本次目录名` 单独判分，无需重跑模型。若已经判完，只想刷新报告，用 `.\a7.ps1 report -RunName 本次目录名`。

每题的 `events.jsonl` 保留实际动作。先看 retrieval 的首次候选，再看 check、inconclusive、evidence_conflict、followup、selection。P3 和 P4 不将矛盾证据当成成功，也不因内部判断强制退回两次。模型决定何时提交，退出时程序按证据选快照，证据相当时保留当前补丁。只有独立判分可以确认是否解题。P4 最多给两轮建议，每轮最多两个函数地址。没有可靠线索时会跳过。

## 离线验证

~~~powershell
.\a7.ps1 test
& D:\projects\nlp\conda\envs\nlp\python.exe -B .\scripts\replay_p21.py
& D:\projects\nlp\conda\envs\nlp\python.exe -B .\scripts\replay_dev5.py
~~~

`replay_p21.py` 使用 P2 的 `20261214-113417-387880-full`，只对比原版源码上不同复现脚本的分类。`replay_dev5.py` 读取 `20261214-092306-944077-full`，按补丁哈希、检查类型和内容匹配，沿用历史编辑与阅读顺序。两者都不调用模型，不能推算正式修复率。
