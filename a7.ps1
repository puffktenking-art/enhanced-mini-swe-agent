param(
    [ValidateSet('check','test','replay','audit','locate','locate-v2','docker','run','mini','grade','report')][string]$Action='check',
    [ValidateSet('basic','search','loop','full')][string]$Profile='full',
    [ValidateSet('v0','plain','b','hybrid','hybrid-v2','bc','abc','full')][string]$Variant='full',
    [ValidateSet('dev','first30','second30')][string]$Split='dev',
    [string]$Enable='',
    [string]$Disable='',
    [string]$Task,
    [string]$Tasks='',
    [switch]$AllDev,
    [int]$MaxChecks=0,
    [int]$StepLimit=0,
    [double]$BatchCny=0,
    [string]$RunName
)
$ErrorActionPreference = 'Stop'
$before = Get-Location
try {
    . (Join-Path (Split-Path -Parent $PSScriptRoot) 'activate-nlp.ps1')
    Set-Location -LiteralPath $PSScriptRoot
    $python = Join-Path $env:CONDA_PREFIX 'python.exe'
    $env:TEMP = $env:TMP = (Join-Path $PSScriptRoot 'tmp')
    New-Item -ItemType Directory -Force -Path $env:TEMP | Out-Null
    $env:PYTHONUTF8 = '1'
    $env:PYTHONDONTWRITEBYTECODE = '1'
    $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
    $env:LITELLM_LOCAL_MODEL_COST_MAP = 'True'
    if ($Action -in @('grade','report') -and $RunName -notmatch '^\d{8}-\d{6}-\d{6}-(full|loop|basic|search|mini)$') {
        throw 'Supply -RunName with the folder name printed by run.'
    }
    switch ($Action) {
        'check'  {
            $cli = @('-B','run.py','--profile',$Profile,'--variant',$Variant)
            if ($Enable) { $cli += @('--enable',$Enable) }
            if ($Disable) { $cli += @('--disable',$Disable) }
            if ($Task) { $cli += @('--task',$Task) }
            if ($Tasks) { $cli += @('--tasks',$Tasks) }
            if ($AllDev) { $cli += @('--all-dev') }
            if ($MaxChecks -gt 0) { $cli += @('--max-checks',$MaxChecks) }
            if ($BatchCny -gt 0) { $cli += @('--batch-cny',$BatchCny) }
            & $python @cli
        }
        'test'   { & $python -B -m pytest -q --basetemp (Join-Path $env:TEMP ('pytest-'+[guid]::NewGuid().ToString('N'))) }
        'replay' { & $python -B scripts/replay_verify.py }
        'audit'  { & $python -B scripts/audit_runs.py }
        'locate' { & $python -B scripts/compare_navigation.py }
        'locate-v2' { & $python -B scripts/compare_v2.py --split $Split }
        'docker' { & $python -B scripts/check_env.py --docker }
        'run'    {
            $cli = @('-B','run.py','--live','--profile',$Profile,'--variant',$Variant)
            if ($Enable) { $cli += @('--enable',$Enable) }
            if ($Disable) { $cli += @('--disable',$Disable) }
            if ($Task) { $cli += @('--task',$Task) }
            if ($Tasks) { $cli += @('--tasks',$Tasks) }
            if ($AllDev) { $cli += @('--all-dev') }
            if ($MaxChecks -gt 0) { $cli += @('--max-checks',$MaxChecks) }
            if ($BatchCny -gt 0) { $cli += @('--batch-cny',$BatchCny) }
            & $python @cli
        }
        'mini'   {
            $cli = @('-B','scripts/run_mini_dev.py','--live')
            if ($Task) { $cli += @('--task',$Task) }
            if ($Tasks) { $cli += @('--tasks',$Tasks) }
            if ($AllDev) { $cli += @('--all-dev') }
            if ($StepLimit -gt 0) { $cli += @('--step-limit',$StepLimit) }
            if ($BatchCny -gt 0) { $cli += @('--batch-cny',$BatchCny) }
            & $python @cli
        }
        'grade'  {
            & wsl.exe -d docker-d -- bash ./scripts/grade-dev.sh $RunName
            if ($LASTEXITCODE -eq 0) { & $python -B scripts/report.py $RunName }
        }
        'report' { & $python -B scripts/report.py $RunName }
    }
    if ($LASTEXITCODE -ne 0) { throw "A7-Lite command failed ($LASTEXITCODE)." }
} finally {
    Set-Location -LiteralPath $before.Path
}
