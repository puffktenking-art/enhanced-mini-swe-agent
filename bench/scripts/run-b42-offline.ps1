param([ValidateSet('Dev','Test','Check')][string]$Stage='Check')
$ErrorActionPreference='Stop'
$root = 'D:\projects\nlp'
. "$root\activate-nlp.ps1"
$env:MSWEA_SILENT_STARTUP='1'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTHONHASHSEED='0'
$env:PYTHONUTF8='1'
$env:PYTHONPATH="$root\mini-swe-agent\src"
$env:TIKTOKEN_CACHE_DIR="$root\reports\function-audit\tiktoken"
$env:MSWEA_GLOBAL_CONFIG_DIR="$root\config\b42-offline"
$jobs=@{Dev='dev13'; Test='test30'; Check='check'}
& "$root\conda\envs\nlp\python.exe" -B -u "$PSScriptRoot\b42_offline.py" $jobs[$Stage]
exit $LASTEXITCODE
