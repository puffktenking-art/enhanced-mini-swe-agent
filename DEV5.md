# 五道开发题与全量 23 题对照实验

## 未见 Test 四题小样本

Test 总计 300 道。reports/test-catalog.csv 按仓库和题目标题标注类型，并标出目前本地可识别的历史样本。标题自动分类适合筛选，存在含混和交叉类别。configs/test-pilot.json 冻结四道题，每个仓库和问题类型各一。四题均未出现在已核对的 80 道本地历史样本内，且来自 Dev 未出现的仓库。名单仅使用公开 Issue 信息。小样本用来排查掉点与成本，无法估计整个 Test 的解题率。

~~~powershell
Set-Location D:\projects\nlp\A7-Lite
.\test-pilot.ps1 Plan
.\test-pilot.ps1 Prepare
.\test-pilot.ps1 A7Balance -Live
.\test-pilot.ps1 A7Control -Live
.\test-pilot.ps1 Compare -Baseline 'A7Balance 的运行目录名' -Candidate 'A7Control 的运行目录名'
~~~

Prepare 获取固定 Git 提交和缺少的 Docker 镜像，并离线核对题目与镜像中的源码树。两组正式运行都用已有的官方 DeepSeek 直连 Key 和 deepseek-flash，读取 benchmark-test-pilot 中的公开输入，再用独立 Test harness 判分。配置的参考费用预算每组 4 元，具体以账单为准。去掉 -Live 可免费预览。

A7Balance 和 A7Control 分别是 P22Balance 与 P22Control 的入口别名。两组请求上限一致，A7Control 额外启用根据补丁选择控制测试。可用 Mini 阶段另跑原版 mini。

先记录逐题胜负、容器或请求故障，以及同费率费用。两组共同失败的题单独分析。需要修改算法时用 Dev 调整，再用另外预先冻结的题检查泛化。

## P22Control 按补丁选择控制测试

~~~powershell
Set-Location D:\projects\nlp\A7-Lite
.\dev5.ps1 P22Control -Focus -ApiProvider openai
.\dev5.ps1 P22Control -Focus -ApiProvider openai -Live
~~~

第一条只预览。带 -Live 的命令生成补丁并自动独立判分。试跑 marshmallow-1359、astroid-1196 和 pvlib-1707。前两道用于检查能否追回 P22Balance 全量中的退步，最后一道用于检查能否保住已通过的数值边界题。使用 -AllDev 替换 -Focus 可以跑全量 23 道。

P22Control 在 edit 或 restore 返回里推荐一项公开控制测试，依据实际修改函数、条件分支和配置项排序。推荐只从任务原版仓库读取，测试仍由 Agent 决定并使用原有 check 工具执行。已在原版失败的检查会退出推荐；配置测试如果没有还原题目的输入形状，可以将它的非默认设置带入复现。events.jsonl 的 control_suggestion 保存推荐内容，check 保存执行结果。

预算与 P22Balance 相同，通常是 22 次请求、8 次检查；已有的一次证据触发窗口仍最多增加 3 次请求和 3 次检查。筛选过程只执行本地静态分析，不额外请求模型或启动容器。正式分析看独立判分和同费率总成本，并核对代理账单。

## P22Balance 按验证证据追加修正

~~~powershell
Set-Location D:\projects\nlp\A7-Lite
.\dev5.ps1 P22Balance -Focus -ApiProvider openai
.\dev5.ps1 P22Balance -Focus -ApiProvider openai -Live
~~~

第一条只预览。正式运行自动生成补丁和独立判分。将 -Focus 替换为 -AllDev 可运行全部 23 道 Dev 题。三个小样本和 P22Lean -Focus 完全相同。基准仍为 22 次模型请求和 8 次容器检查。提交前出现有证据的失败，或代码新增数值分界但成功检查尚未涉及该分界和报告输入设置时，模型可得到一次修正窗口。这个窗口额外允许最多 3 次请求和 3 次容器检查，仍受到单题费用、整批费用和时长限制。

原版失败到补丁通过的复现检查和原版、补丁均通过的对照检查继续分别记账。若同一输入的旧测试先肯定原版症状、随后在别处失败，且新测试改变了该预期并已得到成对验证，程序会跳过那条未在当前补丁上运行的旧测试。已观测的候选测试结果仍保留。边界提示从当前 Python diff 的 AST 生成，静态检查只判断已通过测试是否提到对应调用、阈值和显式设置。这个指标用于安排下一次检查。候选版本之间只在共同测试有明确胜负、旧版本已验证且保留新版本的全部已观察通过项时回退。

| 文献 | 本仓库使用的思想 |
|---|---|
| [SWE-agent](https://arxiv.org/abs/2405.15793) | 将文件、边界表达式和失败反馈直接放进工具结果 |
| [Agentless](https://lingming.cs.illinois.edu/publications/fse2025.pdf) | 分开使用问题复现和回归测试，并谨慎处理生成测试 |
| [SWT-Bench](https://proceedings.neurips.cc/paper_files/paper/2024/hash/94f093b41fc2666376fb1f667fe282f3-Abstract-Conference.html) | 同时关注修复前后结果和测试是否触达改动处 |
| [SWE-Search](https://arxiv.org/html/2410.20285) | 根据具体失败决定是否继续修正 |
| [SWE-Gym](https://arxiv.org/html/2412.21139) | 让补丁生成与候选评价分别依赖各自证据 |

这里使用 AST 提示、确定性测试和已有编辑快照。实验效果以独立评测和成本日志衡量。轨迹里搜索 repair_window、superseded_probe 和 fallback，可以查到触发原因。正式比较使用官方通过数、同费率总估算、实付费用及每道通过题的费用。三题用于诊断，扩大样本后再比较总体表现。

## P22Lean 三题试跑

~~~powershell
Set-Location D:\projects\nlp\A7-Lite
.\dev5.ps1 P22Lean -Focus -ApiProvider openai
.\dev5.ps1 P22Lean -Focus -ApiProvider openai -Live
~~~

第一条只预览。带 -Live 的命令生成补丁后自动独立判分。三题分别检查 marshmallow-1359 能否追回、pvlib-1707 能否保持通过，以及 astroid-1333 能否减少无效请求。两轮之间使用同一模型和已修好的判分镜像。

P22Lean 保留 P2.2-A 的初始导航和主动提交。每题最多 22 次模型请求（含重试）和 8 次容器执行。瞬时网络错误最多重试两次，仍受请求数、时间和费用预留约束。超时与网关异常可能发生扣费，报告单列预留额。仅报告裁剪后的失败摘要给模型，轨迹保留原始检查输出。repo 内的测试优先核对所改代码附近的原有契约。两次读到相同的行时只输出新行与变化行，显式 reread 可以取回完整区间。

三题通过后可把 -Focus 换成 -AllDev 跑 23 题。结果目录由终端打印。总费用用同一参考费率或代理实付账单对比。

Windows 上的 mini 入口会在模型请求期间维持 WSL 会话。若 Docker 容器丢失，会保存已有轨迹并中止批次，状态记为 ContainerUnavailable。这样的批次不能作为完整对照结果。若代理账户支持 gpt-6.1-sol，以下两组都加 -ApiProvider openai，保持模型一致。

## 全量 23 道 Dev 题（Mini vs P2.2-A）

`dev5.ps1` 支持 `-AllDev`，自动读取上级目录 `benchmark-dev` 的全部 23 道 SWE-bench Lite Dev 题目，默认批预算为 `BatchCny = 25`，默认使用 DeepSeek 直连。下列命令显式选用 Sub2API 上的 OpenAI，用于复现原来的对照。各阶段的单题上限以预览结果为准。

~~~powershell
Set-Location D:\projects\nlp\A7-Lite
# 0 费用预检（核对 23 题列表、模型与树哈希）
.\dev5.ps1 Mini -AllDev -ApiProvider openai
.\dev5.ps1 P22A -AllDev -ApiProvider openai

# 正式运行（先跑 Mini，再跑 P22A；每轮结束自动 Docker 官方判分，P22A 会自动生成 dev-comparison.md）
.\dev5.ps1 Mini -AllDev -ApiProvider openai -Live
.\dev5.ps1 P22A -AllDev -ApiProvider openai -Live
~~~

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
