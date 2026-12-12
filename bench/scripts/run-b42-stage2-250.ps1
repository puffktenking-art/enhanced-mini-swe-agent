param(
    [ValidatePattern('^[a-zA-Z0-9_-]+$')]
    [string]$RunName = ('b42-stage2-250-' + (Get-Date -Format 'yyyyMMdd-HHmmss')),
    [ValidateSet('both','original','b42')][string]$Arm = 'both',
    [ValidateSet('bm25','bm25_graph','issue_graph','issue_graph_v2')][string]$Variant = 'issue_graph',
    [ValidateSet(2,10)][int]$TaskCount = 2,
    [string[]]$InstanceIds = @(),
    [switch]$Evaluate,
    [switch]$WithRepairController,
    [switch]$DeduplicateContext,
    [switch]$CContext,
    [switch]$PlanOnly,
    [ValidateRange(1,8)][int]$Workers = 1
)
$ErrorActionPreference = 'Stop'
if ($WithRepairController -and $Variant -ne 'issue_graph') { throw 'B4.6 is pinned to V1 issue_graph.' }
if ($CContext -and ($Variant -ne 'issue_graph' -or $DeduplicateContext)) { throw 'CContext requires V1 without DeduplicateContext.' }
. D:\projects\nlp\activate-nlp.ps1
$env:PYTHONPATH = 'D:\projects\nlp\mini-swe-agent\src'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:MSWEA_SILENT_STARTUP = '1'
$env:LITELLM_LOCAL_MODEL_COST_MAP = 'True'
$env:MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT = '1'
$python = 'D:\projects\nlp\conda\envs\nlp\python.exe'
$runRoot = Join-Path 'D:\projects\nlp\bench\runs' $RunName
$ids = @('marshmallow-code__marshmallow-1343','pydicom__pydicom-1694')
$manifest = Get-Content 'D:\projects\nlp\bench\scripts\lite-dev-10.json' -Raw | ConvertFrom-Json
$items = if ($InstanceIds.Count -gt 0) { @($manifest | Where-Object { $_.instance_id -in $InstanceIds }) }
         elseif ($TaskCount -eq 10) { @($manifest) }
         else { @($manifest | Where-Object { $_.instance_id -in $ids }) }
if ($InstanceIds.Count -gt 0 -and $items.Count -ne $InstanceIds.Count) { throw 'Requested InstanceIds are missing from the manifest.' }
if ($items.Count -ne $TaskCount -and $InstanceIds.Count -eq 0) { throw 'Requested tasks are missing from the manifest.' }
$ids = @($items | ForEach-Object { $_.instance_id })
$arms = if ($Arm -eq 'both') { @('original','b42') } else { @($Arm) }
$plans = @()
foreach ($it in $items) {
    foreach ($selectedArm in $arms) {
        $out = Join-Path (Join-Path $runRoot $it.instance_id) $selectedArm
        $runArgs = @('-B','-m','minisweagent.run.benchmarks.b42_local',$it.task,$it.repo,$out,
            '--docker-image',$it.image,'--model','openai/gpt-4.1-mini-2025-04-14',
            '--steps','250','--cost-limit','3','--wall-time-limit','0')
        if ($selectedArm -eq 'b42') {
            $runArgs += @('--with-retrieval','--retrieval-variant',$Variant,'--full-context')
            if ($WithRepairController) { $runArgs += '--with-repair-controller' }
            if ($DeduplicateContext) { $runArgs += '--deduplicate-context' }
            if ($CContext) { $runArgs += '--c-context' }
        }
        $plans += [pscustomobject]@{instance_id=$it.instance_id; arm=$selectedArm; image=$it.image; args=$runArgs}
    }
}
if ($PlanOnly) {
    foreach ($plan in $plans) {
        & $python @($plan.args) --plan-only
        if ($LASTEXITCODE -ne 0) { throw "Plan validation failed: $($plan.instance_id) $($plan.arm)" }
    }
    return
}
# A fresh directory prevents concurrent launches from overwriting a running experiment.
if (Test-Path -LiteralPath $runRoot) { throw 'RunName already exists. Use a new RunName; results will not be deleted.' }
foreach ($it in $items) {
    & D:\docker\bin\docker.cmd image inspect $it.image *> $null
    if ($LASTEXITCODE -ne 0) { throw "Image is not available locally: $($it.image)" }
}
New-Item -ItemType Directory -Path $runRoot -ErrorAction Stop | Out-Null
@{steps=250;cost_limit=3;wall_time_limit=0;variant=$Variant;full_context=$true;b46=[bool]$WithRepairController;
  deduplicate_context=[bool]$DeduplicateContext;
  c_context=[bool]$CContext;
  model='openai/gpt-4.1-mini-2025-04-14';instance_ids=$ids;plans=$plans;auto_evaluate=[bool]$Evaluate} |
    ConvertTo-Json -Depth 8 | Set-Content (Join-Path $runRoot 'experiment-settings.json') -Encoding UTF8
$status = Join-Path $runRoot 'status.log'
$failed = @()
if ($Workers -le 1) {
    foreach ($plan in $plans) {
        $label = "$($plan.instance_id).$($plan.arm)"
        Write-Host "Running $label (up to 250 calls)"
        "$(Get-Date -Format o) START $label" | Add-Content $status
        try {
            $ErrorActionPreference = 'Continue'
            & $python @($plan.args) *> (Join-Path $runRoot "$label.log")
            $code = $LASTEXITCODE
        } finally {
            $ErrorActionPreference = 'Stop'
        }
        "$(Get-Date -Format o) END $label exit=$code" | Add-Content $status
        if ($code -ne 0) { $failed += $label }
    }
} else {
    # Pool mode: same plans, same logs, just several python processes at once.
    $queue = [System.Collections.Queue]::new()
    foreach ($plan in $plans) { $queue.Enqueue($plan) }
    $running = @()
    while ($queue.Count -gt 0 -or $running.Count -gt 0) {
        while ($running.Count -lt $Workers -and $queue.Count -gt 0) {
            $plan = $queue.Dequeue()
            $label = "$($plan.instance_id).$($plan.arm)"
            $proc = Start-Process -FilePath $python -ArgumentList @($plan.args) -NoNewWindow -PassThru `
                -RedirectStandardOutput (Join-Path $runRoot "$label.log") `
                -RedirectStandardError (Join-Path $runRoot "$label.log.err")
            "$(Get-Date -Format o) START $label pid=$($proc.Id)" | Add-Content $status
            Write-Host "Running $label (up to 250 calls, pid=$($proc.Id))"
            $running += [pscustomobject]@{ Label = $label; Proc = $proc; T0 = (Get-Date) }
        }
        Start-Sleep -Seconds 5
        foreach ($r in @($running)) {
            if ($r.Proc.HasExited) {
                $code = $r.Proc.ExitCode
                $secs = [math]::Round(((Get-Date) - $r.T0).TotalSeconds)
                "$(Get-Date -Format o) END $($r.Label) exit=$code ${secs}s" | Add-Content $status
                if ($code -ne 0) { $failed += $r.Label }
                $running = @($running | Where-Object { $_.Proc.Id -ne $r.Proc.Id })
            }
        }
    }
}
"$(Get-Date -Format o) BATCH_DONE failed=$($failed.Count)" | Add-Content $status
if ($failed.Count) { Write-Host "FAILED (files retained): $($failed -join ', ')" }
if ($Evaluate) {
    "$(Get-Date -Format o) EVALUATION_START" | Add-Content $status
    & $python -B D:\projects\nlp\bench\scripts\merge_predictions.py $runRoot *> (Join-Path $runRoot 'merge.log')
    if ($LASTEXITCODE -ne 0) { throw 'Prediction merge failed. See merge.log.' }
    try {
        $ErrorActionPreference = 'Continue'
        & wsl.exe -d docker-d -u root -- bash /mnt/d/projects/nlp/bench/scripts/eval-pair.sh "/mnt/d/projects/nlp/bench/runs/$RunName" *> (Join-Path $runRoot 'evaluation.log')
        $evaluationExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = 'Stop'
    }
    "$(Get-Date -Format o) EVALUATION_END exit=$evaluationExit (inspect reports and evaluation.log)" | Add-Content $status
}
Write-Host "Results: $runRoot"
