# V1-Light 逐题实验手册

在 VS Code 用“文件 → 打开文件夹”打开 `D:\projects\nlp\A7-BC-15ce5f5`，再点“终端 → 新建终端”。CMD 和 PowerShell 都可以。下面的命令每次只复制一行，等终端重新出现提示符后再执行下一行。`light.cmd` 自动使用 D 盘的 nlp 环境。

## 这次要验证什么

同一题、同一版本的代码、模型和 C，分别运行三次。A 和 4.6 都关闭。这里的 E0 仍包含 C 的补丁与验证逻辑，不代表原版 mini-SWE-agent。

|组别|给 C 的初始提示|用途|
|---|---|---|
|E0|不注入 B 的检索结果|观察 C 独立修复的能力|
|E1|V1 原有完整提示|和 E2 比较，观察缩短上下文的影响|
|E2|V1-Light 精简提示|和 E0 比较，观察加入轻量定位的影响|

E1、E2 保持相同的 V1 候选、排序和供诊断用的原始检索记录。Light 只改变首次交给模型的提示。保留最多 8 个候选的路径、行号、符号名，前三个各附开头最多 6 行，重叠行只展示一次。目标是含提示语约 500 tokens 以内。遇到特别长的路径时优先保留地址。模型仍可自己打开文件和继续搜索。没有新增自动二次检索或 Embedding 调用。

## 先预览，不花 API 费用

~~~bat
.\light.cmd List
.\light.cmd Preview 1
~~~

`Preview 1` 会打印两组提示文件的位置以及 E2 实际提示。题号可以换成 2、3 或 4。还可以按需执行下列两项，已检查过可跳过。

~~~bat
.\light.cmd Check
.\light.cmd Smoke
~~~

- `Check` 离线重算 23 道 Dev，逐项对照已存档 V1，检查代码片段、顺序和提示长度。参考补丁只用于事后统计，不交给模型。
- `Smoke` 用第 2 题的 Docker 环境、固定动作验证注入、回滚和提交。它不调用付费模型，也不计入成绩。

## 逐题运行

只有 `Run` 会调用 OpenAI。每条只跑一道题的一组，沿用 `openai/gpt-5.4-mini-2026-03-17`、temperature 0、seed 7、最多 250 次模型调用、每组每题费用阈值 0.60 美元。三组一题合计阈值 1.80 美元，四题全做为 7.20 美元。最后一次请求可能使费用超过阈值。建议先看完第 1 题再决定是否继续。运行中保持电脑唤醒。

`Eval` 使用 WSL 的 `docker-d` 和本地 SWE-bench Lite Dev 判分器。它只评当前题已经完成的组。也可在每组后单独评，如 `.\light.cmd Eval 1 E2`。运行和判分都会自动更新报告。

### 第 1 题　pydicom-1694

参考函数在第 1 名。观察目标明确时，短提示是否足以完成修复。

~~~bat
.\light.cmd Run 1 E0
.\light.cmd Run 1 E1
.\light.cmd Run 1 E2
.\light.cmd Eval 1
~~~

### 第 2 题　marshmallow-1359

参考函数在第 5 名。它在 Light 中只保留地址，观察模型能否主动打开该处。

~~~bat
.\light.cmd Run 2 E0
.\light.cmd Run 2 E1
.\light.cmd Run 2 E2
.\light.cmd Eval 2
~~~

### 第 3 题　pydicom-1413

参考文件排第 3，参考函数未进入前 8。观察模型能否从文件线索继续查找。

~~~bat
.\light.cmd Run 3 E0
.\light.cmd Run 3 E1
.\light.cmd Run 3 E2
.\light.cmd Eval 3
~~~

### 第 4 题　astroid-1333

参考文件和函数都没有进入前 8。观察错误方向的提示是否干扰 C。参考补丁只代表一种修复方式。

~~~bat
.\light.cmd Run 4 E0
.\light.cmd Run 4 E1
.\light.cmd Run 4 E2
.\light.cmd Eval 4
~~~

## 去哪里看结果

~~~bat
.\light.cmd Report
~~~

打开 `D:\projects\nlp\bench\runs\b42-light-dev4\round-1\report.md`，在 VS Code 按 `Ctrl+Shift+V` 预览。也可以看同目录的 `paired.csv`。该报告只汇总本入口当前轮的运行。

1. 先看判分。`Submitted` 只代表交出了补丁。`resolved` 才是通过，`unresolved` 未通过，`empty` 为空补丁。`pending` 表示要运行 Eval。`infra`、`ambiguous`、`error` 需要核查判分日志，暂不统计为退步。
2. 再看“逐题比较”。例如 E1 未通过、E2 通过，表示 Light 相对完整提示救回一题。如果 E0 也通过，仍不能说加入 B 在该题提高了修复率。两组都通过时，再比较总输入、调用次数和费用。提示长度只计 B 添加的第一条消息。
3. 有差异时进入 `题目编号\E2`，先看 `hints.txt`，再到 `trajectory.json` 搜目标函数或路径，看模型实际查了什么，最后看 `prediction.patch` 和 `grade.json`。E0 不生成 B 的提示文件。离线对照文件在 `D:\projects\nlp\bench\runs\b42-light-dev4\offline`。
4. 四题覆盖四种定位情况，用于诊断。判断泛化能力还需要冻结设置后在未参与调参的题目上验证。

## 休眠、中断和重跑

- 同轮同题同组有 `result.json` 时重复 Run 会跳过。已完成 Run 但 Eval 中断，只需重复 Eval。遇到 `changed` 或 `check-injection` 先检查文件或注入，勿直接使用该行。
- 若提示 `Interrupted run preserved`，先确认原进程已经退出。保留旧目录，换轮号重试。修改了算法、配置或镜像时也用新轮号。同题三组放在同一轮，避免把不同配置的数据混用。
- 下列是重做第 1 题的示例，三条 Run 会重新计费。正常首轮无需执行。

~~~bat
.\light.cmd Run 1 E0 -Round 2
.\light.cmd Run 1 E1 -Round 2
.\light.cmd Run 1 E2 -Round 2
.\light.cmd Eval 1 -Round 2
.\light.cmd Report -Round 2
~~~
