# Dot-source in a new PowerShell session. No credentials or API calls.
param(
    [ValidatePattern('^[a-zA-Z0-9_-]+$')]
    [string]$Snapshot,
    [string]$BData = 'E:\DockerData\NLP_B'
)

$BRepo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..') -ErrorAction Stop).Path
$BRunner = (Resolve-Path -LiteralPath "$BData\harness\Scripts\python.exe" -ErrorAction Stop).Path
$BStage = $BRepo
if ($Snapshot) {
    $BStage = (Resolve-Path -LiteralPath "$BData\team\$Snapshot" -ErrorAction Stop).Path
    if (-not (Test-Path -LiteralPath "$BStage\team.json" -PathType Leaf) -or
        (Test-Path -LiteralPath "$BStage\local-draft.txt")) {
        throw 'Expected a committed tree created with stage_team.py.'
    }
}
$BScripts = Join-Path $BStage 'bench\scripts'
$BExternal = Join-Path $BData 'external'
$env:PYTHONPATH = "$BStage\src;$BScripts;$BStage;$BExternal\SWE-agent;$BExternal\SWE-bench"
$env:PYTHONUTF8 = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONHASHSEED = '0'
$env:PYTHONNOUSERSITE = '1'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
$env:MSWEA_GLOBAL_CONFIG_DIR = "$BData\config"
$env:MSWEA_LOG_DIR = "$BData\logs"
$env:MSWEA_SILENT_STARTUP = '1'
$env:MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT = '1'
$env:MSWEA_HTTPBIN_WHEELS = "$BData\wheels\httpbin39v3"
$env:HF_HOME = "$BData\hf"
$env:HF_HUB_DISABLE_TELEMETRY = '1'
$env:XDG_CACHE_HOME = "$BData\cache"
$env:TIKTOKEN_CACHE_DIR = "$BData\tiktoken"
$env:TEMP = "$BData\tmp"
$env:TMP = $env:TEMP
$env:TMPDIR = $env:TEMP
$env:PYTEST_DEBUG_TEMPROOT = $env:TEMP
$env:PYTHON_HISTORY = "$BData\tmp\.python_history"
$env:PIP_CACHE_DIR = "$BData\pip"
$env:UV_CACHE_DIR = "$BData\cache\uv"
$env:RUFF_CACHE_DIR = "$BData\cache\ruff"
$env:MPLCONFIGDIR = "$BData\cache\matplotlib"
$env:IPYTHONDIR = "$BData\config\ipython"
$env:JUPYTER_CONFIG_DIR = "$BData\config\jupyter"
$env:JOBLIB_TEMP_FOLDER = $env:TEMP
if ((Test-Path -LiteralPath "$BData\config\docker" -PathType Container) -and
    (Get-Command docker -ErrorAction SilentlyContinue) -and -not $env:DOCKER_CONTEXT) {
    $pipe = if ($env:DOCKER_HOST) { $env:DOCKER_HOST } else { docker context inspect --format '{{.Endpoints.docker.Host}}' }
    if ($pipe -match '^npipe://[./]+/pipe/[\w.-]+$') {
        $env:DOCKER_HOST = $pipe
        $env:DOCKER_CONFIG = "$BData\config\docker"
        $env:BUILDX_CONFIG = "$BData\config\buildx"
    }
}
$env:LITELLM_LOCAL_MODEL_COST_MAP = 'True'
$env:LITELLM_TELEMETRY = 'False'
$env:SWE_AGENT_LOG_DIR = "$BData\logs\sweagent"
$env:SWE_AGENT_CONFIG_DIR = "$BExternal\SWE-agent\config"
$env:SWE_AGENT_TOOLS_DIR = "$BExternal\SWE-agent\tools"
$env:SWE_AGENT_TRAJECTORY_DIR = "$BData\logs\sweagent\trajectories"
if (-not (Test-Path -LiteralPath $env:SWE_AGENT_TRAJECTORY_DIR -PathType Container)) {
    New-Item -ItemType Directory -Path $env:SWE_AGENT_TRAJECTORY_DIR -Force | Out-Null
}
$env:DISABLE_TELEMETRY = '1'
$env:DO_NOT_TRACK = '1'
$env:GIT_TERMINAL_PROMPT = '0'
if (Test-Path -LiteralPath 'D:\Git\bin\bash.exe' -PathType Leaf) {
    $env:MSWEA_BASH_PATH = 'D:\Git\bin\bash.exe'
}
if (($env:PATH -split ';') -notcontains "$BData\harness\Scripts") {
    $env:PATH = "$BData\harness\Scripts;$env:PATH"
}
Write-Output "Source $BStage"
Write-Output "Data   $BData"
