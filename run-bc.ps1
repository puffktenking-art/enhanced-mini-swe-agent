param(
    [ValidateSet('Check','Smoke','Run')][string]$Stage='Check',
    [ValidateSet('V1','V1-Full','V1-Light','V3-A','V3-B','V3-C','C-only')][string]$Variant='V3-C',
    [string]$Issue='marshmallow-code__marshmallow-1359'
)
$ErrorActionPreference='Stop'
$root='D:\projects\nlp'
. "$root\activate-nlp.ps1"
Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONDONTWRITEBYTECODE='1'
$env:MSWEA_SILENT_STARTUP='1'
$env:LITELLM_LOCAL_MODEL_COST_MAP='True'
$env:MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT='1'
$env:PYTHONHASHSEED='0'
$env:PYTHONUTF8='1'
$env:PYTHONPATH="$PSScriptRoot\src"
$env:TIKTOKEN_CACHE_DIR="$root\reports\function-audit\tiktoken"
if ($Stage -ne 'Run') { $env:MSWEA_GLOBAL_CONFIG_DIR="$root\config\b42-offline" }
& "$root\conda\envs\nlp\python.exe" -B -u "$PSScriptRoot\experiments\patch_diagnosis\run_bc.py" $Stage $Variant $Issue
exit $LASTEXITCODE
