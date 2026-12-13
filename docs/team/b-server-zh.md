# B 模块在 Linux 服务器上继续开发

完整智能体请从 [A + B + C 协作入口](abc-collab-zh.md) 开始。协作分支已包含新旧两版 C，可以按实验配置直接导出。

下面保留 B 单独开发分支 `feature/b-v1-light` 的使用方法。该分支从 `feature/repo-diagnosis` 的 `989398c` 继续，包含 B 的 4.2、4.6、V1-Light 以及交给 C 的接口。下面的切换和推送命令只适用于独立开发 B。

## 第一次使用

先进入服务器上你自己的数据目录。以下示例假设服务器已配置 GitHub SSH 且有权读取私有仓库。登录学校服务器和登录 GitHub 使用的凭据相互独立。

~~~bash
git clone -b feature/b-v1-light git@github.com:puffktenking-art/enhanced-mini-swe-agent.git
cd enhanced-mini-swe-agent
git status -sb
~~~

已克隆过仓库的同学在该仓库中执行 `git fetch origin` 和 `git switch feature/b-v1-light` 即可。切分支前先保存原有工作。

## B 独立开发

在仓库根目录运行。下面将环境、分词器和缓存放在仓库旁边的个人目录，不需要 root。若已有自己的 nlp 环境，可跳过创建并激活现有环境。

~~~bash
export B_HOME="$(dirname "$PWD")/.b-nlp"
export CONDA_PKGS_DIRS="$B_HOME/pkgs"
export XDG_CACHE_HOME="$B_HOME/cache"
export TMPDIR="$B_HOME/tmp"
export TIKTOKEN_CACHE_DIR="$B_HOME/tiktoken"
export MSWEA_GLOBAL_CONFIG_DIR="$B_HOME/config"
export LITELLM_LOCAL_MODEL_COST_MAP=True
mkdir -p "$TMPDIR" "$TIKTOKEN_CACHE_DIR" "$MSWEA_GLOBAL_CONFIG_DIR"
conda create -y -p "$B_HOME/envs/nlp" python=3.11 pip
conda activate "$B_HOME/envs/nlp"
python -m pip install -e . pytest pytest-asyncio tiktoken pyarrow
python -c 'import tiktoken; print(tiktoken.get_encoding("o200k_base").name)'
~~~

首次安装依赖和获取分词表需要联网，不调用付费模型。如果服务器不能下载分词表，可以从已有的 o200k_base 缓存复制 `fb374d419588a4632f3f557e76b4b70aebbca790` 到 `$TIKTOKEN_CACHE_DIR`。以后重新登录时重新执行 export 和 conda activate 即可。

~~~bash
python -m pytest -q tests/enhanced/test_b_modules.py tests/enhanced/test_retrieval_v3.py tests/enhanced/test_c_context.py tests/enhanced/test_v1_light_standalone.py
python -m pytest -q tests/enhanced/test_failure_routing.py tests/enhanced/test_validation.py
~~~

第一行检查 B 的检索、V3、完整上下文和 Light。Light 测试如果显示 skipped，请先准备分词表再重跑。第二行检查 4.6 失败分流和验证。以上使用测试自建的小仓库，无需 Docker、SWE-bench 数据或 OpenAI 密钥。

|目标|代码位置|
|---|---|
|V1 检索、BM25 与图|`src/minisweagent/enhanced/repository/retrieval.py`|
|V3 对照|`src/minisweagent/enhanced/repository/v3/`|
|原完整上下文|`src/minisweagent/enhanced/repository/c_context.py`|
|V1-Light|`src/minisweagent/enhanced/repository/v4/navigation.py`|
|动态二次检索与置信度|`repository/v4/policy.py`、`signals.py`、`reretrieve.py`|
|调用关系、继承和公开测试导航|`repository/v4/links.py`、`trace.py`、`state.py`|
|检索交付与动态更新|`src/minisweagent/enhanced/guidance.py`|
|4.6 独立模块|`src/minisweagent/enhanced/repair/`、`repair_agent.py`|
|B 给 C 的接入点|`src/minisweagent/enhanced/mini_bc.py`|
|联合实验和快照复核|`bench/scripts/b_trial.py`、`b_bc.py`、`b_paired.py`、`b_flow.py`、`b_recheck.py`|
|公开回归测试选择和复核|`repository/v4/catalog.py`、`bench/scripts/b_abc.py`、`b_alignment.py`|

Light 仍保留 V1 排序。置信度、新证据过滤、二次检索、调用链和公开测试导航均有对应的独立实验组。原四题的 E0 至 E4 都关闭 4.6。B-Trace 使用短导航、复现与对照提示以及重复动作检查。BC-Paired 进一步复核当前补丁的公开检查，BC-Flow 还会识别停滞、拒绝确认有回归的补丁。

下面是扩展的纯 B 测试。只有环境相关的测试依赖 WSL、容器或额外的本地数据。纯 B 分支不导入 C 专属的测试。

~~~bash
export PYTHONPATH="$PWD/src:$PWD/bench/scripts"
python -m pytest -q -ra tests/enhanced --ignore=tests/enhanced/test_mini_bc.py \
    --ignore=tests/enhanced/test_wsl_docker.py bench/scripts \
    --ignore=bench/scripts/test_b_paired.py
~~~

## 可选的 B+C 联调测试

先完成上面的环境设置。下面在一个新目录组合 B 当前提交和 C 的固定提交 `3acd066`。脚本会在遇到有冲突的同名文件时停止，并将完整的提交号写入 `team.json`。本地未提交的工作不会被导出。复现旧版 C 时，给 `stage_team.py` 传入 `--c 043f2e05e4c250c590a60ce83d8816133516b1f4`，同时用 `--b` 指定相应实验的 B 完整提交号。

~~~bash
git fetch origin feature/patch-diagnosis
BC_DIR="$(mktemp -d "$TMPDIR/bc.XXXXXX")/stage"
python bench/scripts/stage_team.py "$BC_DIR" &&
(cd "$BC_DIR" && PYTHONPATH="$BC_DIR/src:$BC_DIR/bench/scripts" \
    python -m pytest -q tests/enhanced/test_mini_bc.py bench/scripts/test_b_bc.py \
    tests/enhanced/test_paired_checks.py tests/enhanced/test_stall.py)
~~~

仅在这个临时目录中导入 C 的依赖。不要把临时目录提交回 B 分支。直接在纯 B 分支运行 `test_mini_bc.py` 会缺少 C 的 contracts、patch 和 versioning 等模块。

`light.cmd`、`light.ps1` 和 `run-bc.ps1` 是早期 Windows 入口，仍依赖当时的本机目录。新的运行和评测入口在 `bench/scripts/`，环境、数据和镜像单独准备。设置 `B_PAIRED_DATA` 指向含有公开任务清单和归档的 Dev 目录后，可以在组合目录执行 `python -m pytest -q bench/scripts/test_b_paired.py`，需要已缓存的 pydicom 开发镜像。此组使用固定动作，不调用模型服务。

## 加入 A 的通用模块

当前固定 A 为 `0c950cb`。脚本只提取题面分析、复现计划、测试选择和比较，以及验证门限与对应单元测试。它不会复制按题号编写的修复脚本或历史实验产物。复现时需要本地已有这三个版本的 Git 对象。

~~~bash
git fetch origin feature/member-a-v8.1-eb6ae5f feature/patch-diagnosis
ABC_DIR="$(mktemp -d "$TMPDIR/abc.XXXXXX")/stage"
python bench/scripts/stage_team.py "$ABC_DIR" --a &&
(cd "$ABC_DIR" && PYTHONPATH="$ABC_DIR/src:$ABC_DIR/bench/scripts:$ABC_DIR" \
    python -m pytest -q -ra tests/enhanced/test_issue.py tests/enhanced/test_testing.py \
    tests/enhanced/test_v7_gate.py bench/scripts/test_b_abc.py)
~~~

不设置 `B_PAIRED_DATA` 时，涉及真实镜像的检查会跳过。准备好公开 Dev 数据和开发镜像后，设置该变量并再次运行即可。联合实验依次检验 B、B+C 和 A+B+C。A 的选测只使用原始检出中的公开测试。原始检出没有通过的候选测试无法用来证明补丁引入了回归。

## 保存服务器上的修改

查看 `git status -sb` 和 `git diff`，确认要提交的文件。以只修改 navigation.py 为例。

~~~bash
git add src/minisweagent/enhanced/repository/v4/navigation.py
git diff --cached
git commit -m "Improve V1-Light navigation"
git push origin feature/b-v1-light
~~~
