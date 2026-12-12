param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-zA-Z0-9_-]+$')][string]$RunName,
    [int]$Workers = 2,
    [string[]]$Skip = @(),
    [switch]$Evaluate
)
# Resume a stage-two run with a small worker pool.
#  - plans with predictions.jsonl are skipped
#  - labels listed in -Skip (e.g. tasks already running elsewhere) are left untouched
#  - other leftover directories are removed before a fresh launch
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

$queue = @()
foreach ($plan in $plans) {
    $label = "$($plan.instance_id).$($plan.arm)"
    $out = $plan.args[5]
    if (Test-Path (Join-Path $out 'predictions.jsonl')) { continue }
    if ($Skip -contains $label) { continue }
    $queue += [pscustomobject]@{ Label = $label; Args = @($plan.args); Out = $out }
}

"$(Get-Date -Format o) PAR_START $RunName workers=$Workers queued=$($queue.Count) skip=$($Skip -join ',')" | Add-Content $status
if ($queue.Count -eq 0) { "$(Get-Date -Format o) PAR_NOTHING_TO_DO" | Add-Content $status }

$failed = @()
$pending = [System.Collections.Queue]::new()
foreach ($item in $queue) { $pending.Enqueue($item) }
$running = @()

while ($pending.Count -gt 0 -or $running.Count -gt 0) {
    while ($running.Count -lt $Workers -and $pending.Count -gt 0) {
        $job = $pending.Dequeue()
        if (Test-Path $job.Out) {
            Remove-Item -LiteralPath $job.Out -Recurse -Force
            "$(Get-Date -Format o) CLEAN $($job.Label) (incomplete leftover)" | Add-Content $status
        }
        $logPath = Join-Path $runRoot "$($job.Label).log"
        $proc = Start-Process -FilePath $python -ArgumentList $job.Args -NoNewWindow -PassThru `
            -RedirectStandardOutput $logPath -RedirectStandardError "$logPath.err"
        "$(Get-Date -Format o) START $($job.Label) pid=$($proc.Id)" | Add-Content $status
        $running += [pscustomobject]@{ Job = $job; Proc = $proc; T0 = (Get-Date) }
    }
    Start-Sleep -Seconds 5
    foreach ($r in @($running)) {
        if ($r.Proc.HasExited) {
            $code = $r.Proc.ExitCode
            $secs = [math]::Round(((Get-Date) - $r.T0).TotalSeconds)
            $hasPred = Test-Path (Join-Path $r.Job.Out 'predictions.jsonl')
            if ($code -eq 0 -and $hasPred) {
                "$(Get-Date -Format o) END $($r.Job.Label) exit=0 ${secs}s" | Add-Content $status
            } else {
                "$(Get-Date -Format o) END $($r.Job.Label) exit=$code ${secs}s FAILED(hasPred=$hasPred)" | Add-Content $status
                $failed += $r.Job.Label
            }
            $running = @($running | Where-Object { $_.Proc.Id -ne $r.Proc.Id })
        }
    }
}

"$(Get-Date -Format o) PAR_DONE failed=$($failed.Count)" | Add-Content $status

if ($Evaluate) {
    "$(Get-Date -Format o) EVALUATION_START" | Add-Content $status
    & $python -B D:\projects\nlp\bench\scripts\merge_predictions.py $runRoot *> (Join-Path $runRoot 'merge.log')
    & wsl.exe -d docker-d -u root -- bash /mnt/d/projects/nlp/bench/scripts/eval-pair.sh "/mnt/d/projects/nlp/bench/runs/$RunName" *> (Join-Path $runRoot 'evaluation.log')
    $evaluationExit = $LASTEXITCODE
    "$(Get-Date -Format o) EVALUATION_END exit=$evaluationExit" | Add-Content $status
}
if ($failed.Count) { "FAILED: $($failed -join ', ')" }
