param(
    [ValidateSet('check','test','docker','run','grade','report')][string]$Action='check',
    [ValidateSet('basic','search','loop','full')][string]$Profile='full',
    [string]$Task,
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
    if ($Action -in @('grade','report') -and $RunName -notmatch '^\d{8}-\d{6}-\d{6}-(full|loop|basic|search)$') {
        throw 'Supply -RunName with the folder name printed by run.'
    }
    switch ($Action) {
        'check'  { & $python -B run.py }
        'test'   { & $python -B -m pytest -q --basetemp (Join-Path $env:TEMP ('pytest-'+[guid]::NewGuid().ToString('N'))) }
        'docker' { & $python -B scripts/check_env.py --docker }
        'run'    {
            $cli = @('-B','run.py','--live','--profile',$Profile)
            if ($Task) { $cli += @('--task',$Task) }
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
