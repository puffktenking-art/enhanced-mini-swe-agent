param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-zA-Z0-9_-]+$')][string]$RunName,
    [switch]$Evaluate
)
# Resume an interrupted stage-two run: execute only plans that have no predictions yet.
$ErrorActionPreference = 'Continue'
. D:\projects\nlp\activate-nlp.ps1
$env:PYTHONPATH = 'D:\projects\nlp\mini-swe-agent\src'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:MSWEA_SILENT_STARTUP = '1'
$env:LITELLM_LOCAL_MODEL_COST_MAP = 'True'
$env:MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT = '1'
$python = 'D:\projects\nlp\conda\envs\nlp\python.exe'

$runRoot = Join-Path 'D:\projects\nlp\bench\runs' $RunName
$settingsPath = Join-Path $runRoot 'experiment-settings.json'
if (-not (Test-Path $settingsPath)) { throw "No experiment settings in $runRoot" }
$settings = Get-Content $settingsPath -Raw | ConvertFrom-Json
$status = Join-Path $runRoot 'status.log'
$plans = @($settings.plans)

"$(Get-Date -Format o) RESUME_START $RunName plans=$($plans.Count)" | Add-Content $status

$failed = @()
foreach ($plan in $plans) {
    $label = "$($plan.instance_id).$($plan.arm)"
    $out = $plan.args[5]
    if (Test-Path (Join-Path $out 'predictions.jsonl')) {
        "$(Get-Date -Format o) SKIP $label (already has predictions)" | Add-Content $status
        continue
    }
    if (Test-Path $out) {
        # A previous attempt died before writing predictions; start from a clean directory.
        Remove-Item -LiteralPath $out -Recurse -Force
        "$(Get-Date -Format o) CLEAN $label (incomplete leftover)" | Add-Content $status
    }
    $t0 = Get-Date
    "$(Get-Date -Format o) START $label" | Add-Content $status
    & $python @($plan.args) *> (Join-Path $runRoot "$label.log")
    $code = $LASTEXITCODE
    $secs = [math]::Round(((Get-Date) - $t0).TotalSeconds)
    if ($code -eq 0) {
        "$(Get-Date -Format o) END $label exit=0 ${secs}s" | Add-Content $status
    } else {
        "$(Get-Date -Format o) END $label exit=$code ${secs}s FAILED" | Add-Content $status
        $failed += $label
    }
}
"$(Get-Date -Format o) BATCH_DONE failed=$($failed.Count)" | Add-Content $status

if ($Evaluate) {
    "$(Get-Date -Format o) EVALUATION_START" | Add-Content $status
    & $python -B D:\projects\nlp\bench\scripts\merge_predictions.py $runRoot *> (Join-Path $runRoot 'merge.log')
    & wsl.exe -d docker-d -u root -- bash /mnt/d/projects/nlp/bench/scripts/eval-pair.sh "/mnt/d/projects/nlp/bench/runs/$RunName" *> (Join-Path $runRoot 'evaluation.log')
    $evaluationExit = $LASTEXITCODE
    "$(Get-Date -Format o) EVALUATION_END exit=$evaluationExit" | Add-Content $status
}
if ($failed.Count) { "FAILED: $($failed -join ', ')" }
