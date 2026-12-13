# A + B + C 协作入口

`feature/abc-integration` 包含 A 的通用题面分析、复现计划和测试选择，B 的 4.2 仓库导航和 4.6 复查，以及 C 的修改、版本管理和提交。当前工作树使用新版 C。两个版本的源码都在这个分支的历史里，不需要另行合并队友分支。实验只使用 A 的通用接口，没有按题号选择修复脚本的逻辑。[成绩与限制](b-results-zh.md) 记录了两套完整体的结果、三组对照和费用口径。[三种配置的 Test 20 脱敏轨迹](traces/README.md) 提供逐消息元数据和重新导出方法，不包含模型文本或补丁内容。

在首轮 20 题中，建议用 `ABC-Guide-Preview` 继续开发。它解出 6 题，旧版解出 5 题，新版总费用低 5.7%。同条件下 mini-SWE-agent 解出 7 题、SWE-agent 解出 5 题。若要核对历史结果，请按下表分别导出固定版本。

## 克隆与复现

发布时仓库公开，推送改动需要写权限。以下命令使用 Linux 个人数据目录和 Python 3.12。完整克隆该分支的历史，固定配置按提交号取文件。浅克隆可先执行 `git fetch --unshallow origin`。本机的 Windows 环境见 [B 本机说明](b-local-zh.md)。

~~~bash
git clone --branch feature/abc-integration --single-branch https://github.com/puffktenking-art/enhanced-mini-swe-agent.git
cd enhanced-mini-swe-agent
export LAB="$(dirname "$PWD")/abc-lab"
export TMPDIR="$LAB/tmp" XDG_CACHE_HOME="$LAB/cache"
export PIP_CACHE_DIR="$LAB/cache/pip" TIKTOKEN_CACHE_DIR="$LAB/cache/tiktoken"
export MSWEA_GLOBAL_CONFIG_DIR="$LAB/config" MSWEA_LOG_DIR="$LAB/logs"
export LITELLM_LOCAL_MODEL_COST_MAP=True MSWEA_SILENT_STARTUP=1
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD/src:$PWD/bench/scripts:$PWD"
mkdir -p "$TMPDIR" "$MSWEA_GLOBAL_CONFIG_DIR" "$MSWEA_LOG_DIR" "$TIKTOKEN_CACHE_DIR"
python3.12 -m venv "$LAB/env"
source "$LAB/env/bin/activate"
python -m pip install -e . pytest pytest-asyncio pyarrow tiktoken
python -c 'import tiktoken; tiktoken.get_encoding("o200k_base")'
python -m pytest -q -ra -o "cache_dir=$LAB/cache/pytest" \
  bench/scripts/test_stage_profiles.py bench/scripts/test_b_abc.py \
  bench/scripts/test_b_budget.py bench/scripts/test_b_seal.py \
  tests/enhanced/test_returns.py tests/enhanced/test_issue.py tests/enhanced/test_testing.py
~~~

首次安装和下载分词表需要联网。上述检查不调用模型。未配置本地开发镜像与 `B_PAIRED_DATA` 时，依赖镜像的测试会显示跳过。运行固定配置只读取 Git 提交，不读取本地未提交改动。

| 实验 | `--profile` 及运行参数 | B | C | A |
|---|---|---|---|---|
| 旧版完整体 | `ABC-Guide` | `d1ae7e2` | `043f2e0` | `0c950cb` |
| 新版完整体 | `ABC-Guide-Preview` | `d1ae7e2` | `3acd066` | `0c950cb` |
| 独立 B | `B-Trace` | `de98f1e` | — | — |
| 原始 mini | `mini` | `de98f1e` | — | — |
| 上游 SWE-agent | `SWE-agent` | `de98f1e` | — | — |
| 旧 B+C（Dev 与 Test 20 题） | `BC-Guard` | `1c50fdf` | `043f2e0` | — |

每次用新目录导出。已存在目录会被拒绝。两套完整体共用 A 和 B。新版 C 开启编号预览、复合检查拆分和提交复查，旧版走原有的提交方式。封存输入时保留了三组参考方案当时的真实代码版本。

~~~bash
RUN="$(mktemp -d "$LAB/run.XXXXXX")"
for ARM in ABC-Guide ABC-Guide-Preview B-Trace BC-Guard mini SWE-agent; do
    python bench/scripts/stage_team.py "$RUN/$ARM" --profile "$ARM" || exit 1
    cat "$RUN/$ARM/team.json"
done
~~~

本次 Windows 实验使用 Git 的 `core.autocrlf=true`。在全新 Windows 目录采用同样设置后，五组和旧 B+C 的导出文件与实测快照逐字节一致。Git 的换行设置会影响 `git archive` 的输出。Linux 和 Windows 导出的文本或 `team.json` 可能因换行符而有不同的摘要。请在一次比较中始终采用同一导出环境，保留每组在该环境实际生成的校验值。

## Windows 工作区

本机协作目录为 `E:\course files\NLP_B\abc-integration`。在这里新开 PowerShell，下例从 Git 导出一份新的快照并运行无模型的提交检查。选旧版时把第一行改成 `$Arm = 'ABC-Guide'`。历史测试树名分别是 `abc14-final`、`abc14p-final`。数据、日志和环境变量的位置见 [本机实验和复核](b-local-zh.md)。

~~~powershell
$Arm = 'ABC-Guide-Preview'
. .\bench\scripts\b-env.ps1
$Name = 'team-' + [guid]::NewGuid().ToString('N')
& $BRunner -B "$BScripts\stage_team.py" "$BData\team\$Name" --profile $Arm
if ($LASTEXITCODE) { throw 'Snapshot failed' }
. .\bench\scripts\b-env.ps1 -Snapshot $Name
& $BRunner -B "$BScripts\b_trial.py" $BData pydicom__pydicom-1694 $Arm $Name
~~~

## 在开发镜像里跑通提交

这一节需要本地 Docker、可用的开发数据和与数据版本对应的镜像。Git 只带代码、版本信息和汇总结果。开发数据目录为 `$DATA/bench/dev`，其中有公开输入 `tasks.json` 和按完整提交号命名的 `archives/*.tar.gz`。本次的 Dev 镜像来自团队修正过的 `a7devfix` 镜像集。确认镜像来源和版本后再运行。推理环境使用 `--network=none` 和 `--pull=never`。

~~~bash
export DATA="$LAB/data"
docker image inspect a7devfix/sweb.eval.x86_64.pydicom_1776_pydicom-1694:v1-20261212 --format '{{.Id}}'
mkdir -p "$DATA/runs" "$DATA/reports"
for ARM in ABC-Guide ABC-Guide-Preview; do
    TREE="$RUN/$ARM"
    (cd "$TREE" && PYTHONPATH="$TREE/src:$TREE/bench/scripts:$TREE" \
        python bench/scripts/b_trial.py "$DATA" pydicom__pydicom-1694 "$ARM" "smoke-$(date +%s)") || exit 1
done
~~~

`DATA` 可改成实际挂载的数据目录。两个示例都用固定动作验证容器、修改、公开检查和最终导出，不调用模型。结果写入 `runs/smoke`，不能用于计算解题率。只有需要新准备公开 Dev 数据时才运行以下命令。它从本地 Lite 开发集 Parquet 读取公开题面和版本，并从对应仓库下载源码。

~~~bash
python bench/scripts/b42_prepare.py "$DATA/bench/dev-1.parquet" "$DATA/bench/dev" --workers 2
~~~

正式实验使用独立的 `runs/paid` 和同一个 `accounting/usage.sqlite`。收费运行需要同时指定 `--paid` 和 `--key-file`，不向容器转发密钥。共享额度在 SQLite 事务中预留，未确认请求保留占款，不能靠删除账本重置。请在各自的数据目录使用自己的配置。

SWE-agent 比较依赖上游提交 `3ea751c087f32b16e039a2233dd6eefecef325d5` 及其默认工具和离线依赖。判分依赖 SWE-bench 评测环境。切换版本时同时核对镜像摘要、生成驱动、模型和判分脚本。只更换配置名不能复现这些外部依赖。

## 在队友机器上校准相同的 20 道 Test 题

`bench/scripts/team_test20.json` 只记录公开标识与校验值，前 16 道和追加 4 道保持同序。另备原始 SWE-bench Lite Test Parquet 及本机已缓存的评测镜像，指定环境变量 `LITE_TEST` 指向该文件。以下命令先提取四个公开字段并核对镜像和源码。校准阶段才使用评测字段。在判分环境中准备本次使用的 SWE-bench 5.0.2（提交 `02e7a74ffd0b707aab73d203fe87bdc7c76afc8e`），确认其 `swebench` 包可导入。这里的脚本不会拉取镜像，也不会发起模型调用。

~~~bash
TRIAL="$(mktemp -d "$LAB/test20.XXXXXX")"
python bench/scripts/prepare_team_test.py "$LITE_TEST" "$TRIAL"
mapfile -t IDS < <(python -c 'import json,sys; print(*(x["instance_id"] for x in json.load(open(sys.argv[1]))), sep="\n")' "$TRIAL/bench/holdout01/tasks.json")
python bench/scripts/b_grade.py "$LITE_TEST" "$TRIAL/reports/controls" --test-images --calibrate "${IDS[@]}"
python bench/scripts/b_calibration.py "$TRIAL/bench/cohort01.json" "$TRIAL/bench/eligible01.json" "$TRIAL/reports/controls"
~~~

首个命令也可加 `--cache /path/to/archives`，从已存在的公开归档缓存中复制并校验，无需再次从镜像导出。校准应得到 16 + 4 道合格题且无排除项。如不一致，应检查题面、基础提交、镜像和评测环境，不能拿分母更小的结果来比较。新建的试验只有一个 `01` 计划，原实验的 `02` 计划用于在已有 16 题的基础上验证扩展完整性。

同组运行用相同的 `$TRIAL`，固定 `--split holdout01`。按上表在对应导出目录中执行 `b_trial.py`，完成五组后回到协作仓库，用 `b_seal.py` 核验预测和账本，再用 `b_grade.py --predictions` 批量判分，最后用 `b_compare.py` 生成配对表。对网络传输中断的任务，保留原始错误和金额预留。仅在原任务没有预测文件时才允许一次独立重跑，使用独立的组名和 `b_seal.py --recovery-group`，不替换已完成的失败答案。

## 验证单题入口

本次推理与判分环境使用 Python 3.12.7、PyArrow 26.0.1、Tiktoken 0.14.0、LiteLLM 1.113.3、Pydantic 2.14.4、Typer 0.29.3、OpenAI 3.68.0 和 SWE-ReX 1.4.0。这些版本用于排查环境差异。SWE-agent 需要能读到上游仓库的 Git 提交，使用默认的 `registry`、`edit_anthropic`、`review_on_submit_m` 工具。可选文件映射所用的 Linux x86_64 离线 wheel 放在 `$TRIAL/wheels/swe-tools`。本机为 CPython 3.8 到 3.11 分别准备了 `tree-sitter==0.21.3` 和 `tree-sitter-languages==1.10.2`。

在准备好公开输入、镜像和快照后，下面命令用固定动作检查第一道 Test 题的入口，不读取答案，也不需要密钥。每次运行使用新的检查名。

~~~bash
(
    set -eu
    ARM=ABC-Guide-Preview
    TREE="$RUN/$ARM"
    cd "$TREE"
    export PYTHONPATH="$TREE/src:$TREE/bench/scripts:$TREE"
    python bench/scripts/b_trial.py "$TRIAL" "${IDS[0]}" "$ARM" "check-$(date +%s)-$$" --split holdout01
)
~~~

如需自行做一次收费推理，确认预算并在仓库外设置好只对本人可读的密钥文件。将检查名换成 `h01`，在同一条命令后追加 `--paid --key-file "$KEY_FILE"`，其中 `KEY_FILE` 为该文件的绝对路径。预先准备好各组的外部依赖，按所需的 `ARM`、`ID` 逐一执行。所有组共享同一个 `TRIAL` 及账本，提交目录为 `$TRIAL/runs/paid/h01/$ID/$ARM`。不要把密钥内容粘贴进命令行。运行 SWE-agent 时还需确保上游源码可以导入，并把 `SWE_AGENT_LOG_DIR` 和 `SWE_AGENT_TRAJECTORY_DIR` 指向自己的日志目录。

## 已有 100 份预测时复核

下例延续上面的新目录，假设五组在 `h01` 各有 20 份预测，没有需要恢复的任务。它会检查本机账本和预测文件，在干净的容器中判分，再生成费用、配对统计和可离线查看的 HTML 报告。判分需要本机的真实预测目录和账本。只有 Git 文件时可先阅读汇总成绩，不能据此重算补丁得分。

~~~bash
(
    set -eu
    ARMS=(mini SWE-agent B-Trace ABC-Guide ABC-Guide-Preview)
    test "${#IDS[@]}" -eq 20
    python bench/scripts/b_seal.py "$TRIAL" "${ARMS[@]}" --group h01
    for ARM in "${ARMS[@]}"; do
        PRED=()
        for ID in "${IDS[@]}"; do
            PRED+=("$TRIAL/runs/paid/h01/$ID/$ARM")
        done
        python bench/scripts/b_grade.py "$LITE_TEST" "$TRIAL/reports/h01" --predictions "${PRED[@]}"
    done
    python bench/scripts/b_seal.py "$TRIAL" "${ARMS[@]}" --group h01
    REPORT="$TRIAL/reports/test20"
    python bench/scripts/b_compare.py "$TRIAL" "$TRIAL/reports/h01" "$REPORT" \
        --groups h01 --arms "${ARMS[@]}" --keys "${IDS[@]}" \
        --controls "$TRIAL/bench/eligible01.json" \
        --data "$TRIAL/bench/holdout01" --labels "$LITE_TEST"
    python bench/scripts/b_dashboard.py "$TRIAL/reports/test20.html" "Test=$REPORT"
)
~~~

若某个组有正式的恢复记录，两次封存均需传 `--recovery-group`，根据封存文件各条目的 `recovery_group` 选择对应预测目录，并在比较的 `--groups` 中同时给出两次的组名。探索新的代码改动时，先在 Dev 上验证，不在已公布的 Test 题中挑选补丁。

## 只复核基础环境异常

先检查所有题的 `grade.json`。如果有 `infra`，保留首轮目录，排查构建、资源与输出解析问题。首轮 `resolved`、`unresolved`、`empty`、`invalid` 一律保留。只把 `infra` 对应的原始预测交回同一个离线判分器，不重新调用模型。下面的示例使用完整的 `h01` 组。若有网络中断后单独生成的预测，按各条目的封存记录取原目录。

~~~bash
(
    set -eu
    ARMS=(mini SWE-agent B-Trace ABC-Guide ABC-Guide-Preview)
    python bench/scripts/b_seal.py "$TRIAL" "${ARMS[@]}" --group h01
    FIRST="$TRIAL/reports/h01"
    AGAIN="$TRIAL/reports/h01-repeat"
    VERIFIED="$TRIAL/reports/h01-verified"
    mapfile -t RETRY < <(python - "$TRIAL" <<'PY'
from pathlib import Path
import json, sys
root = Path(sys.argv[1])
for grade in sorted((root / "reports" / "h01").glob("*/*/grade.json")):
    if json.loads(grade.read_text(encoding="utf-8"))["status"] == "infra":
        print(root / "runs" / "paid" / "h01" / grade.parent.parent.name / grade.parent.name)
PY
    )
    test "${#RETRY[@]}" -gt 0
    python bench/scripts/b_grade.py "$LITE_TEST" "$AGAIN" --predictions "${RETRY[@]}"
    python bench/scripts/b_grade_retry.py "$FIRST" "$AGAIN" "$VERIFIED"
    python bench/scripts/b_compare.py "$TRIAL" "$VERIFIED" "$TRIAL/reports/test20-verified" \
        --groups h01 --arms "${ARMS[@]}" --keys "${IDS[@]}" \
        --controls "$TRIAL/bench/eligible01.json" \
        --data "$TRIAL/bench/holdout01" --labels "$LITE_TEST"
)
~~~

`b_grade_retry.py` 要求复核集合恰好覆盖全部环境异常，逐项核对题号、基础提交、镜像、补丁、脚本摘要及判分报告。若仍有异常，应先解决评测环境问题。工具只向新目录写入索引和结果副本，日志用同一文件系统的硬链接保留，请勿编辑。用 `sources.json` 可以查到原始及采用的记录摘要。

若全部异常都发生在构建期间，日志尚无 `Start Test Output` 标记，可给上面的 `b_grade.py` 命令额外加 `--retry-build-from "$FIRST"`。这会先验证上一轮的题目、提交、补丁、评测脚本、环境及日志，再把容器执行评测命令的等待上限从 360 秒调到 900 秒。它不改变测试内容、判分函数或模型的推理预算。新记录保存上一轮的判分文件摘要和本次等待上限。如果异常类型不同，只给确认未到测试阶段的那部分使用这个选项。

## 复现旧 B+C 与三组扩测

原 20 题的追加组使用 `BC-Guard`。该版本来自旧 B+C 开发集实验，未接入 A。三组扩测使用 `mini`、`SWE-agent`、`ABC-Guide-Preview`。扩测复用前 20 道题的原预测，新生成 30 题。前 20 题用于选择两套完整体中的较优方案，报告会单列后 30 题。

[50 题清单](../../bench/scripts/team_test50.json) 的 `primary` 完整保留原 20 题，`extension` 是新增 30 题。用上一节相同的 Parquet、离线镜像和校准方式，在独立目录中检查这两批公开输入。下例继承前面设置的 `LAB`、`LITE_TEST` 与 Python 环境，不发起模型调用。

~~~bash
(
    set -eu
    EXT="$(mktemp -d "$LAB/test50.XXXXXX")"
    python bench/scripts/prepare_team_test.py "$LITE_TEST" "$EXT" --roster bench/scripts/team_test50.json
    mapfile -t ALL < <(python -c 'import json,sys; print(*(x["instance_id"] for x in json.load(open(sys.argv[1]))), sep="\n")' "$EXT/bench/holdout01/tasks.json")
    test "${#ALL[@]}" -eq 50
    python bench/scripts/b_grade.py "$LITE_TEST" "$EXT/reports/controls" --test-images --calibrate "${ALL[@]}"
    python bench/scripts/b_calibration.py "$EXT/bench/cohort01.json" "$EXT/bench/eligible01.json" "$EXT/reports/controls"
    printf '%s\n' "$EXT"
)
~~~

如从头复现，保留上例打印的 `EXT` 路径。为三组分别导出固定快照，用同一份 50 题数据、模型、限额和账本逐题推理。三组完成后，按上节方法校验 50 题，分别用全部题目和 `extension` 的 30 题生成对照表。旧 B+C 只用 `team_test20.json` 的清单。历史五组也不扩展为六组各 50 题。已有历史记录时，请复用原预测，避免重新付费。

在一份全新生成的 50 题记录上，可以用下面的命令分别计算 50 题和新增 30 题。把 `EXT` 指向上一步查看过的目录。示例假定三组都使用 `h01`，每个任务有且只有一份预测，不包含网络中断恢复或待复核的判分。全部操作均在本地进行，不生成新预测。

~~~bash
(
    set -eu
    ARMS=(mini SWE-agent ABC-Guide-Preview)
    CTL="$EXT/bench/eligible01.json"
    mapfile -t ALL < <(python -c 'import json,sys; p=json.load(open(sys.argv[1])); print(*(p["primary"]+p["extension"]),sep="\n")' "$CTL")
    mapfile -t EXTRA < <(python -c 'import json,sys; print(*json.load(open(sys.argv[1]))["extension"],sep="\n")' "$CTL")
    test "${#ALL[@]}" -eq 50 && test "${#EXTRA[@]}" -eq 30 || exit 1
    python bench/scripts/b_seal.py "$EXT" "${ARMS[@]}" --group h01
    for ARM in "${ARMS[@]}"; do
        PRED=()
        for ID in "${ALL[@]}"; do
            PRED+=("$EXT/runs/paid/h01/$ID/$ARM")
        done
        python bench/scripts/b_grade.py "$LITE_TEST" "$EXT/reports/h01" --predictions "${PRED[@]}"
    done
    python bench/scripts/b_seal.py "$EXT" "${ARMS[@]}" --group h01
    OPTS=(--groups h01 --arms "${ARMS[@]}" --controls "$CTL" --data "$EXT/bench/holdout01" --labels "$LITE_TEST")
    python bench/scripts/b_compare.py "$EXT" "$EXT/reports/h01" "$EXT/reports/test50" "${OPTS[@]}" --keys "${ALL[@]}"
    python bench/scripts/b_compare.py "$EXT" "$EXT/reports/h01" "$EXT/reports/test30" "${OPTS[@]}" --keys "${EXTRA[@]}"
    python bench/scripts/b_dashboard.py "$EXT/reports/test50.html" "累计=$EXT/reports/test50" "新增=$EXT/reports/test30"
)
~~~

对于追加的旧版 B+C，在原 20 题的流程中把 `BC-Guard` 加入 `ARMS`。若已有五组的有效判分，先封存新增组，只对新增的 20 份预测做独立判分，最后把这个目录作为 `--extra-scores` 的参数传给六组比较。离线页面可展开逐题结果和 token 用量，也可以查看两组各自独赢、都解出和都未解出时的 token 差额。

`b_compare.py` 支持 `--extra-scores` 读取独立的追加判分目录。一个题目、一个版本只能找到一个有效判分文件，重复记录一律报错。因此不要把原始失败目录和复核后的目录同时传入。使用本机的逐次扩展记录时，加 `--prior-controls` 指向前 20 题的完整校准文件，`--controls` 指向扩展后的完整校准文件，即可验证原有题目和校准结论没有变化，再按整批或新增题目计算成绩。一次全新准备的 50 题输入已经按 20 + 30 分组，直接使用新校准文件即可。

累计限额由同一账本控制。本次追加实验将 `4d17391` 中的 `bench/scripts/b_budget.py` 单独导出到计费目录，将该目录放在快照模块之前，并以 `python -m b_trial` 启动。最后 31 份预测改用 `915ffd2` 的同一模块。其中 4 份完整体预测已有两组基线，沿用上一阶段的额度。额外额度只对另外 9 题的三组共 27 个已登记且未开始的任务开放，此前支出和未结预留保留。切换计费模块没有改变请求的构造方式、模型、价格、结算逻辑或各组的生成代码。登记授权仅用于本次历史实验。其他团队成员请使用自己的密钥、账本和预算。

## 保留 SWE-agent 超时前的自动提交

SWE-agent 的命令超时后可能已经在上游轨迹中保存了最终提交，但本机在关闭外壳或检查可选依赖时退出。只有轨迹明确标记为 `submitted (exit_command_timeout)`、原来没有预测文件、没有已完成结果且账本已结清时，才可以用 `b_swe_recover.py` 原样导出。先独立记录原始 `manifest.json` 和 `<题号>.traj` 的 SHA-256，再传给导出工具。

~~~bash
python bench/scripts/b_swe_recover.py "$TRIAL" "$ID" "$MANIFEST_SHA256" "$TRAJECTORY_SHA256"
~~~

导出工具核对模型设置、基础提交、镜像、题面、上游版本、轨迹步数、token 计数和实际费用，不调用模型。只使用轨迹中已写入的提交，不提取中间编辑。工具保留原退出状态。只在缺少计时终点时，按运行清单和最终轨迹文件的原始修改时间估算耗时。无法确认的文件映射状态保留为空。之后按常规步骤重新校验封存与判分。

## A 的后续版本与固定对照

比较两套完整体时使用 A 的 `0c950cb`。扩测期间另行检查了 A 的 [V13.2 源码](https://github.com/puffktenking-art/enhanced-mini-swe-agent/tree/f6fbf7ddaaf366b04be88b60a947248d05e4f75e)。在协作分支导出的通用接口中，变化仅涉及 `testing/core.py` 里的外部命令计时和超时处理。完整体实际调用的 `select`、`compare` 以及题面分析、通用验证逻辑没有变化。A 自身的 V13.2 恢复实验采用不同的控制流程，本轮不替换已固定的 Agent，也不合并两份实验的分数。

## 在同一分支继续开发

- 用 `git switch -c` 从协作分支创建自己的工作分支。改动入口分别是 `src/minisweagent/enhanced/issue`、`testing`、`repository/v4`、`repair`、`patch` 和 `versioning`。联合逻辑在 `bench/scripts/b_bc.py`、`b_abc.py`、`b_paired.py`。
- 测新改动时先做本地提交，再用 `python bench/scripts/stage_team.py "$RUN/my-abc" --a`。该命令取当前提交，并把协作提交号写入 `team.json`。只测 B 时用 `--b-only`，只测 B+C 时省略 `--a`。固定的 `--profile` 始终复现历史实验。
- 对接其他版本时先取回相应提交，再传完整的 `--c` 或 `--a` 提交号。团队文件归属记录在 `bench/scripts/team_sources.json`。如果给 A 或 C 新增文件，请同步更新清单并覆盖单独导出测试。
- 新方案只在 Dev 上调整。保留原实验的封存记录。若根据已经看过的 Test 结果改策略，后续需要新的留出集。提交代码和汇总表时排除密钥、环境、运行轨迹、日志、实际补丁、数据标签及账本。
