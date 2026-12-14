# Explicit paid opt-in. Each invocation runs exactly one arm on the saved mini cohort.
[CmdletBinding()]
param(
    [Parameter(Mandatory, Position=0)]
    [ValidateSet('Mini','P0','P1','P2','P21','P2.1','P22A','P2.2-A','P3','P4')]
    [string]$Stage,
    [switch]$Focus,
    [switch]$Live,
    [switch]$SkipGrade,
    [ValidatePattern('^\d{8}-\d{6}-\d{6}-mini$')]
    [string]$Baseline
)
$ErrorActionPreference = 'Stop'
$runner = Join-Path $PSScriptRoot 'a7.ps1'
if ($Stage -eq 'P2.1') { $Stage = 'P21' }
if ($Stage -eq 'P2.2-A') { $Stage = 'P22A' }
if ($Baseline -and $Stage -ne 'P0') { throw '-Baseline is only used by P0.' }
$ids = @('pydicom__pydicom-1139','pydicom__pydicom-1256','marshmallow-code__marshmallow-1343',
         'pylint-dev__astroid-1333','pylint-dev__astroid-1978')
if ($Focus) {
    if ($Stage -notin @('Mini','P21','P22A')) { throw 'Use -Focus with Mini, P21 or P22A.' }
    $ids = $ids[0,3,4]
}
$enabled = @{
    P1 = 'manual'
    P2 = 'manual,behavior'
    P21 = 'manual,behavior,p21'
    P22A = 'manual,behavior,p21,a_lite'
    P3 = 'manual,behavior,reconcile'
    P4 = 'manual,behavior,reconcile,refocus'
}
$parameters = @{Tasks=($ids -join ','); BatchCny=5}
if ($Stage -in @('Mini','P0')) {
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
Write-Host "Stage $Stage / isolated Dev tasks $($ids.Count) / paid inference $($Live.IsPresent)"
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
}
