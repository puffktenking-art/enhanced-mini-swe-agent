# B 模块在 Linux 服务器上继续开发

当前分支为 `feature/b-v1-light`，从 `feature/repo-diagnosis` 的 `989398c` 继续。它包含 B 的 4.2、4.6、V1-Light 以及交给 C 的接口。C 同学的实现仍在 `feature/patch-diagnosis`。原版、其他同学的分支和本机实验数据均保持独立。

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
python -m pip install -e . pytest pytest-asyncio tiktoken
python -c 'import tiktoken; print(tiktoken.get_encoding("o200k_base").name)'
~~~

首次安装依赖和获取分词表需要联网，不调用付费模型。如果服务器不能下载分词表，可以把本机 `D:\projects\nlp\reports\function-audit\tiktoken` 内的 `fb374d419588a4632f3f557e76b4b70aebbca790` 文件复制到 `$TIKTOKEN_CACHE_DIR`。以后重新登录时重新执行 export 和 conda activate 即可。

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
|4.6 独立模块|`src/minisweagent/enhanced/repair/`、`repair_agent.py`|
|B 给 C 的接入点|`src/minisweagent/enhanced/mini_bc.py`|

Light 保留原 V1 排序。置信度、新证据提取、动态二次检索和交付策略仍是计划，尚未单独实现。当前 Light 联调不启用 4.6。

## 可选的 B+C 联调测试

只有做联调时才需要取 C 的代码。下面在独立临时目录组合当前已提交的 B 和 GitHub 上 C 的固定版本 `15ce5f5`，不会覆盖开发分支。先完成上面的环境设置。

~~~bash
git fetch origin feature/patch-diagnosis
C_REV=15ce5f5d6b605fad5a48ebc52f7de2a3efe0cf81
git cat-file -e "$C_REV^{commit}" &&
BC_DIR="$(mktemp -d "$TMPDIR/bc.XXXXXX")" &&
git archive HEAD | tar -x -C "$BC_DIR" &&
git archive "$C_REV" src/minisweagent/enhanced | tar -x -C "$BC_DIR" &&
(cd "$BC_DIR" && PYTHONPATH="$BC_DIR/src" python -m pytest -q tests/enhanced/test_mini_bc.py)
~~~

仅在这个临时目录中导入 C 的依赖。不要把临时目录提交回 B 分支。直接在纯 B 分支运行 `test_mini_bc.py` 会缺少 C 的 contracts、patch 和 versioning 等模块。

`light.cmd`、`light.ps1`、`run-bc.ps1` 和 `experiments/patch_diagnosis/` 下的 Windows 实验入口按原样保留。它们依赖本机 D 盘的任务清单、分词缓存、C 分支的 mini_c_only.py、WSL 和 Docker。`bench/scripts/` 是 B 的离线评测源码，不含本机数据及历史结果。服务器上的正式 SWE-bench 评测仍需要另外配置数据、镜像和 Linux 运行入口。

## 保存服务器上的修改

查看 `git status -sb` 和 `git diff`，确认要提交的文件。以只修改 navigation.py 为例。

~~~bash
git add src/minisweagent/enhanced/repository/v4/navigation.py
git diff --cached
git commit -m "Improve V1-Light navigation"
git push origin feature/b-v1-light
~~~
