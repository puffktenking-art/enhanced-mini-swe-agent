param([ValidateSet('Check','Smoke','Test')][string]$Stage='Check')
$ErrorActionPreference='Stop'
$root='D:\projects\nlp'
. "$root\activate-nlp.ps1"
$env:MSWEA_SILENT_STARTUP='1'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTHONHASHSEED='0'
$env:PYTHONUTF8='1'
$env:PYTHONPATH="$root\mini-swe-agent\src"
$env:TIKTOKEN_CACHE_DIR="$root\reports\function-audit\tiktoken"
$env:MSWEA_GLOBAL_CONFIG_DIR="$root\config\b42-offline"
& "$root\conda\envs\nlp\python.exe" -B -u "$PSScriptRoot\b42_v3.py" $Stage.ToLowerInvariant()
exit $LASTEXITCODE
