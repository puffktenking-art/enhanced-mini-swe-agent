[CmdletBinding()]
param(
    [Parameter(Position=0)]
    [ValidateSet('Plan','Prepare','Mini','P0','P22Balance','P22Control','A7Balance','A7Control','A7Algo','A7AlgoL1','Compare')]
    [string]$Stage = 'Plan',
    [string]$Baseline,
    [string]$Candidate,
    [ValidateSet('deepseek','openai','opencode','sophnet','direct')]
    [string]$ApiProvider = 'sophnet',
    [string]$Model = '',
    [switch]$Live
)
$ErrorActionPreference = 'Stop'
$before = Get-Location
$project = $PSScriptRoot
$workspace = Split-Path -Parent $project
$data = Join-Path $workspace 'benchmark-test-pilot'
$runner = Join-Path $project 'a7.ps1'
if ($Stage -eq 'A7Balance') { $Stage = 'P22Balance' }
if ($Stage -eq 'A7Control') { $Stage = 'P22Control' }
try {
    . (Join-Path $workspace 'activate-nlp.ps1')
    Set-Location -LiteralPath $project
    $python = Join-Path $env:CONDA_PREFIX 'python.exe'
    $env:PYTHONUTF8 = '1'
    $rows = Get-Content (Join-Path $project 'configs/test-pilot.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($Stage -eq 'Plan') {
        & $python -B scripts/test_pilot.py plan
        if ($LASTEXITCODE -ne 0) { throw 'Could not report the Test cohort.' }
        return
    }
    if ($Stage -eq 'Compare') {
        if (!$Baseline -or !$Candidate) { throw 'Supply -Baseline and -Candidate with the two graded run names.' }
        & $runner dev-compare -RunName $Candidate -Baseline $Baseline
        return
    }
    if ($Stage -eq 'Prepare') {
        & $python -B scripts/test_pilot.py checkout
        if ($LASTEXITCODE -ne 0) { throw 'Could not prepare the pinned Git commits.' }
        foreach ($row in $rows) {
            $image = 'swebench/sweb.eval.x86_64.' + $row.id.ToLowerInvariant().Replace('__','_1776_') + ':latest'
            & wsl.exe -d docker-d -- docker image inspect --format '{{.Id}}' $image 2>$null | Out-Null
            if ($LASTEXITCODE -ne 0) {
                Write-Host "Pulling $image"
                & wsl.exe -d docker-d -- docker pull $image
            }
            if ($LASTEXITCODE -ne 0) { throw "Docker image unavailable for $($row.id)." }
        }
        & $python -B scripts/test_pilot.py verify
        if ($LASTEXITCODE -ne 0) { throw 'Test Docker preflight failed.' }
        return
    }

    $parameters = @{Tasks=($rows.id -join ','); Data=$data; Dataset='test'; ApiProvider=$ApiProvider; BatchCny=4}
    if ($Model) { $parameters.Model = $Model }
    if ($Stage -eq 'Mini') {
        $parameters.Action = if ($Live) { 'mini' } else { 'mini-check' }
    } elseif ($Stage -eq 'P0') {
        $parameters.Action = if ($Live) { 'mini' } else { 'mini-check' }
        $parameters.Variant = 'hybrid-v2'
    } else {
        $parameters.Action = if ($Live) { 'run' } else { 'check' }
        $parameters.Variant = 'v2-diff'
        $parameters.Profile = 'full'
        if ($Stage -eq 'A7Algo') {
            $parameters.Enable = 'manual,behavior,p21,a_lite,algo'
            $parameters.MaxChecks = 12
        } elseif ($Stage -eq 'A7AlgoL1') {
            $parameters.Enable = 'manual,behavior,p21,a_lite,algo,l1'
            $parameters.MaxChecks = 12
        } else {
            $parameters.Enable = 'manual,behavior,p21,a_lite,lean,balance'
            if ($Stage -eq 'P22Control') { $parameters.Enable += ',control_select' }
            $parameters.MaxChecks = 8
        }
    }
    if ($Live) {
        & $python -B scripts/test_pilot.py verify
        if ($LASTEXITCODE -ne 0) { throw 'Test Docker preflight failed. Run .\test-pilot.ps1 Prepare first.' }
    }
    $runName = $null
    & $runner @parameters | ForEach-Object {
        if ("$_" -match '^Run:\s+(.+)$') { $runName = Split-Path -Leaf $Matches[1].Trim() }
        Write-Output $_
    }
    if ($Live) {
        if (-not $runName) { throw 'No run directory was printed.' }
        & $runner grade -RunName $runName
    }
}
finally {
    Set-Location -LiteralPath $before.Path
}
