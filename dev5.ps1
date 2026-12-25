# Explicit paid opt-in. Each invocation runs exactly one arm on the saved mini cohort.
[CmdletBinding()]
param(
    [Parameter(Mandatory, Position=0)]
    [ValidateSet('Mini','SWE','P0','P1','P2','P21','P2.1','P22A','P2.2-A','P22Lean','P22Balance','P22Control','Algo','AlgoL1','AlgoL1Adaptive','P3','P4')]
    [string]$Stage,
    [switch]$Focus,
    [switch]$AllDev,
    [switch]$MatchedPilot,
    [switch]$Live,
    [switch]$SkipGrade,
    [ValidateSet('deepseek','openai','opencode','sophnet','direct')]
    [string]$ApiProvider = 'sophnet',
    [string]$Model = '',
    [ValidateRange(0, 10000)]
    [int]$StepLimit = 0,
    [double]$BatchCny = 0,
    [ValidatePattern('^\d{8}-\d{6}-\d{6}-mini$')]
    [string]$Baseline
)
$ErrorActionPreference = 'Stop'
$runner = Join-Path $PSScriptRoot 'a7.ps1'
if ($Stage -eq 'P2.1') { $Stage = 'P21' }
if ($Stage -eq 'P2.2-A') { $Stage = 'P22A' }
if ($AllDev -and $Focus) { throw 'Choose either -Focus or -AllDev, not both.' }
if ($MatchedPilot -and ($AllDev -or $Focus -or $Stage -notin @('Mini','SWE','AlgoL1','AlgoL1Adaptive'))) {
    throw '-MatchedPilot uses one fixed cohort for Mini, SWE, AlgoL1 and AlgoL1Adaptive.'
}
if ($Baseline -and $Stage -ne 'P0') { throw '-Baseline is only used by P0.' }
$ids = @('pydicom__pydicom-1139','pydicom__pydicom-1256','marshmallow-code__marshmallow-1343',
         'pylint-dev__astroid-1333','pylint-dev__astroid-1978')
if ($AllDev) {
    $dataDir = Join-Path (Split-Path -Parent $PSScriptRoot) 'benchmark-dev'
    $ids = @(Get-ChildItem -LiteralPath $dataDir -Directory |
        Where-Object { (Test-Path "$($_.FullName)\task.json") -and (Test-Path "$($_.FullName)\repo") } |
        Sort-Object Name | ForEach-Object { $_.Name })
    if ($ids.Count -eq 0) { throw 'No benchmark-dev tasks found.' }
}
if ($Focus) {
    if ($Stage -eq 'SWE') {
        $ids = $ids[0,3,4]
    } elseif ($Stage -eq 'P22Control') {
        $ids = @('marshmallow-code__marshmallow-1359','pylint-dev__astroid-1196','pvlib__pvlib-python-1707')
    } elseif ($Stage -in @('P22Lean','P22Balance','Algo','AlgoL1','AlgoL1Adaptive')) {
        $ids = @('marshmallow-code__marshmallow-1359','pvlib__pvlib-python-1707',
                 'pylint-dev__astroid-1333')
    } else {
        if ($Stage -notin @('Mini','P21','P22A')) { throw 'This stage does not support -Focus.' }
        $ids = $ids[0,3,4]
    }
}
$enabled = @{
    P1 = 'manual'
    P2 = 'manual,behavior'
    P21 = 'manual,behavior,p21'
    P22A = 'manual,behavior,p21,a_lite'
    P22Lean = 'manual,behavior,p21,a_lite,lean'
    P22Balance = 'manual,behavior,p21,a_lite,lean,balance'
    P22Control = 'manual,behavior,p21,a_lite,lean,balance,control_select'
    Algo = 'manual,behavior,p21,a_lite,algo'
    AlgoL1 = 'manual,behavior,p21,a_lite,algo,l1'
    AlgoL1Adaptive = 'manual,behavior,p21,a_lite,algo,l1,adaptive_verify'
    P3 = 'manual,behavior,reconcile'
    P4 = 'manual,behavior,reconcile,refocus'
}
$effectiveBatch = if ($BatchCny -gt 0) { $BatchCny } elseif ($AllDev) { 25 } else { 5 }
if ($MatchedPilot) {
    $ids = @('astropy__astropy-14182','django__django-11564','pytest-dev__pytest-7490',
             'pytest-dev__pytest-8365','sympy__sympy-13971')
    if ($ApiProvider -ne 'sophnet') { throw 'The matched pilot uses the historical SophNet provider.' }
    if (!$Model) { $Model = 'DeepSeek-V4.1-Flash-1214' }
    if ($Model -eq 'auto') { throw 'Use a fixed model for the matched pilot.' }
    if ($StepLimit -eq 0) { $StepLimit = 250 }
    $env:A7_IMAGE_TAG = 'a7base'
}
$parameters = @{Tasks=($ids -join ','); BatchCny=$effectiveBatch; ApiProvider=$ApiProvider}
if ($MatchedPilot) {
    $parameters.Data = '../benchmark-test30-all'
    $parameters.Dataset = 'test'
    if ($Stage -eq 'Mini') { $parameters.MatchedTransport = $true }
}
if ($Model) { $parameters.Model = $Model }
if ($StepLimit -gt 0) { $parameters.StepLimit = $StepLimit }
if ($Stage -eq 'SWE') {
    $parameters.Action = if ($Live) { 'swe' } else { 'swe-check' }
    $suffix = 'swe'
} elseif ($Stage -in @('Mini','P0')) {
    $parameters.Action = if ($Live) { 'mini' } else { 'mini-check' }
    if ($Stage -eq 'P0') {
        $parameters.Variant = 'hybrid-v2'
        $runs = Join-Path $PSScriptRoot 'runs'
        if (Test-Path -LiteralPath $runs) {
            foreach ($run in (Get-ChildItem -LiteralPath $runs -Directory -Filter '*-mini' | Sort-Object Name -Descending)) {
                if ($Baseline -and $run.Name -ne $Baseline) { continue }
                $path = $run.FullName
                if (!(Test-Path -LiteralPath "$path\report.md")) { continue }
                $cfg = Get-Content -LiteralPath "$path\settings.json" -Raw -Encoding UTF8 | ConvertFrom-Json
                if ($cfg.variant -ne 'mini-swe-agent' -or $cfg.isolation -ne 'base-tree-only-v1' -or
                    ($cfg.ids -join ',') -ne $parameters.Tasks) { continue }
                $priorProvider = if ($cfg.config.api_profile) { $cfg.config.api_profile } else { 'direct' }
                if ($priorProvider -ne $ApiProvider) { continue }
                $summary = Get-Content -LiteralPath "$path\summary.json" -Raw -Encoding UTF8 | ConvertFrom-Json
                if (($summary.results.instance_id -join ',') -ne $parameters.Tasks) { continue }
                $parameters.Baseline = $run.Name
                Write-Host "Matched plain mini: $($run.Name)"
                break
            }
        }
        if (!$parameters.Baseline) {
            if ($Live -or $Baseline) { throw 'Missing isolated, graded baseline. Run .\dev5.ps1 Mini -Live first.' }
            Write-Host 'Offline preview only. Run Mini -Live before P0 -Live.'
        }
    }
    $suffix = 'mini'
} else {
    $parameters.Action = if ($Live) { 'run' } else { 'check' }
    $parameters.Variant = 'v2-diff'
    $parameters.Profile = 'full'
    $parameters.Enable = $enabled[$Stage]
    $parameters.MaxChecks = 12
    $suffix = 'full'
}
$cohort = if ($MatchedPilot) { 'historical Test pilot' } else { 'Dev' }
Write-Host "Stage $Stage / isolated $cohort tasks $($ids.Count) / paid inference $($Live.IsPresent)"
$runName = $null
& $runner @parameters | ForEach-Object {
    if ("$_" -match '^Run:\s+(.+)$') {
        $runName = Split-Path -Leaf $Matches[1].Trim()
    }
    Write-Output $_
}
if (-not $Live) { return }
if ($runName -notmatch "^\d{8}-\d{6}-\d{6}-$suffix$") { throw 'Run ID missing. Check the Run line before grading.' }
$folder = Join-Path $PSScriptRoot "runs/$runName"
$actual = Get-Content -LiteralPath (Join-Path $folder 'settings.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if (($actual.ids -join ',') -ne $parameters.Tasks) { throw 'Unexpected task list.' }
Write-Host "Grade or resume grading with .\a7.ps1 grade -RunName $runName"
if (-not $SkipGrade) {
    & $runner grade -RunName $runName
    Write-Host "Results: $folder\report.md"
    if ($Stage -eq 'P0') { Write-Host "Comparison: $folder\mini-comparison.md" }
    if ($AllDev -and $Stage -notin @('SWE','Mini','P0')) {
        $runs = Join-Path $PSScriptRoot 'runs'
        if (Test-Path -LiteralPath $runs) {
            foreach ($mrun in (Get-ChildItem -LiteralPath $runs -Directory -Filter '*-mini' | Sort-Object Name -Descending)) {
                if (!(Test-Path -LiteralPath "$($mrun.FullName)\report.md")) { continue }
                $mcfg = Get-Content -LiteralPath "$($mrun.FullName)\settings.json" -Raw -Encoding UTF8 | ConvertFrom-Json
                $mprov = if ($mcfg.config.api_profile) { $mcfg.config.api_profile } else { 'direct' }
                if ($mcfg.variant -eq 'mini-swe-agent' -and $mcfg.isolation -eq 'base-tree-only-v1' -and
                    $mprov -eq $ApiProvider -and ($mcfg.ids -join ',') -eq $parameters.Tasks) {
                    & $runner dev-compare -RunName $runName -Baseline $mrun.Name
                    Write-Host "Comparison: $folder\dev-comparison.md"
                    break
                }
            }
        }
    }
}
