param(
    [Parameter(Position=0)][ValidateSet('List','Check','Preview','Smoke','Run','Eval','Report')][string]$Stage='List',
    [Parameter(Position=1)][ValidateRange(1,4)][int]$Case=1,
    [Parameter(Position=2)][ValidateSet('E0','E1','E2','All')][string]$Arm='All',
    [ValidateRange(1,9999)][int]$Round=1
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
$env:PYTHONPATH="$PSScriptRoot\src;$root\bench\scripts"
$env:TIKTOKEN_CACHE_DIR="$root\reports\function-audit\tiktoken"
if ($Stage -ne 'Run') { $env:MSWEA_GLOBAL_CONFIG_DIR="$root\config\b42-offline" }
if ($Stage -in @('Run','Eval','Preview') -and -not $PSBoundParameters.ContainsKey('Case')) {throw 'Provide case number 1-4.'}
if ($Stage -eq 'Run' -and $Arm -eq 'All') { throw 'Run one arm at a time: .\light.cmd Run 1 E2' }
& "$root\conda\envs\nlp\python.exe" -B -u "$PSScriptRoot\experiments\patch_diagnosis\light_dev.py" $Stage $Case $Arm $Round
exit $LASTEXITCODE
