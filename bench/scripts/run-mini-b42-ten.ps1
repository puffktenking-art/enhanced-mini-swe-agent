param(
    [string]$RunName = ('mini-b42-ten-' + (Get-Date -Format 'yyyyMMdd-HHmmss')),
    [ValidateSet('bm25','bm25_graph','issue_graph','issue_graph_embedding')]
    [string]$Variant = 'issue_graph',
    [switch]$FullContext,
    [ValidateSet('both','original','b42')][string]$Arm = 'both',
    [ValidateRange(1,10)][int]$TaskCount = 10,
    [ValidateRange(1,4)][int]$Workers = 1
)
$ErrorActionPreference = 'Continue'
. D:\projects\nlp\activate-nlp.ps1
$env:PYTHONPATH = 'D:\projects\nlp\mini-swe-agent\src'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:MSWEA_SILENT_STARTUP = '1'
$env:LITELLM_LOCAL_MODEL_COST_MAP = 'True'
$env:MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT = '1'

$runRoot = Join-Path 'D:\projects\nlp\bench\runs' $RunName
New-Item -ItemType Directory -Force -Path $runRoot | Out-Null
$status = Join-Path $runRoot 'status.log'
$python = 'D:\projects\nlp\conda\envs\nlp\python.exe'
$items = Get-Content 'D:\projects\nlp\bench\scripts\lite-dev-10.json' -Raw | ConvertFrom-Json
$items = @($items | Select-Object -First $TaskCount)
$settings = @{variant=$Variant; graph_context=$false; full_context=[bool]$FullContext; arm=$Arm; tasks=$TaskCount} | ConvertTo-Json -Compress
$settingsPath = Join-Path $runRoot 'experiment-settings.json'
if (Test-Path $settingsPath) {
    $old = Get-Content $settingsPath -Raw | ConvertFrom-Json
    $new = $settings | ConvertFrom-Json
    if ($old.variant -ne $new.variant -or [bool]$old.graph_context -ne [bool]$new.graph_context -or
        [bool]$old.full_context -ne [bool]$new.full_context -or
        $old.arm -ne $new.arm -or [int]$old.tasks -ne [int]$new.tasks) {
        throw 'Settings differ: use a new RunName.'
    }
} elseif (Test-Path $status) {
    throw 'Existing legacy run: use a new RunName to keep results separate.'
} else { $settings | Set-Content $settingsPath }
$arms = if ($Arm -eq 'both') { @('original','b42') } else { @($Arm) }

"$(Get-Date -Format o) BATCH_START $RunName tasks=$($items.Count) workers=$Workers" | Add-Content $status

# Each worker retries a task up to 3 times: a non-zero exit is almost always a network drop.
$worker = {
    param($py, $runArgs, $out, $logPath, $attemptLog)
    Set-Location 'D:\projects\nlp'
    $attempt = 0
    $secs = 0
    while ($true) {
        $attempt++
        if (Test-Path -LiteralPath $out) { Remove-Item -LiteralPath $out -Recurse -Force }
        $t0 = Get-Date
        & $py @runArgs *> $logPath
        $code = $LASTEXITCODE
        $secs = [math]::Round(((Get-Date) - $t0).TotalSeconds)
        "attempt=$attempt exit=$code ${secs}s $(Get-Date -Format o)" | Add-Content $attemptLog
        if ($code -eq 0 -or $attempt -ge 3) { break }
        Start-Sleep -Seconds 20
    }
    "$code|$attempt|$secs"
}

# Prepare every task first (skip finished, clean leftovers, pull missing images), then schedule.
$queue = New-Object System.Collections.Queue
foreach ($it in $items) {
    foreach ($arm in $arms) {
        $out = Join-Path (Join-Path $runRoot $it.instance_id) $arm
        if (Test-Path (Join-Path $out 'predictions.jsonl')) {
            "$(Get-Date -Format o) SKIP $($it.instance_id) $arm (already done)" | Add-Content $status
            continue
        }
        if (Test-Path $out) {
            Remove-Item -LiteralPath $out -Recurse -Force
            "$(Get-Date -Format o) CLEAN $($it.instance_id) $arm (incomplete leftover)" | Add-Content $status
        }
        $present = & D:\docker\bin\docker.cmd image inspect $it.image 2>$null
        if ($LASTEXITCODE -ne 0) {
            "$(Get-Date -Format o) PULL $($it.instance_id) $($it.image)" | Add-Content $status
            & D:\projects\nlp\bench\scripts\pull-image-via-windows.ps1 -Image $it.image *> (Join-Path $runRoot "$($it.instance_id).pull.log")
        }
        $runArgs = @('-B', '-m', 'minisweagent.run.benchmarks.b42_local', $it.task, $it.repo, $out,
            '--docker-image', $it.image,
            '--model', 'openai/gpt-4.1-mini-2025-04-14', '--steps', '40', '--cost-limit', '0.15')
        if ($arm -eq 'b42') {
            $runArgs += @('--with-retrieval','--retrieval-variant',$Variant)
            if ($FullContext) { $runArgs += '--full-context' }
        }
        $queue.Enqueue([pscustomobject]@{
            Instance = $it.instance_id
            Arm = $arm
            Out = $out
            RunArgs = $runArgs
            LogPath = Join-Path $runRoot "$($it.instance_id).$arm.log"
            AttemptLog = Join-Path $runRoot "$($it.instance_id).$arm.attempts.log"
            Job = $null
        })
    }
}

$live = @()
while ($queue.Count -gt 0 -or $live.Count -gt 0) {
    while ($live.Count -lt $Workers -and $queue.Count -gt 0) {
        $j = $queue.Dequeue()
        "$(Get-Date -Format o) START $($j.Instance) $($j.Arm)" | Add-Content $status
        $j.Job = Start-Job -ScriptBlock $worker -ArgumentList $python, $j.RunArgs, $j.Out, $j.LogPath, $j.AttemptLog
        $live += $j
    }
    Start-Sleep -Seconds 5
    foreach ($j in @($live)) {
        if ($j.Job.State -notin @('Completed','Failed','Stopped')) { continue }
        $jid = $j.Job.Id
        $res = @(Receive-Job $j.Job) | Where-Object { $_ } | Select-Object -Last 1
        Remove-Job $j.Job -Force
        $parts = "$res" -split '\|'
        if ($parts.Count -lt 3) { $parts = @('-1', '?', '?') }
        "$(Get-Date -Format o) END $($j.Instance) $($j.Arm) exit=$($parts[0]) $($parts[2])s attempt=$($parts[1])" | Add-Content $status
        $live = @($live | Where-Object { $_.Job.Id -ne $jid })
    }
}
"$(Get-Date -Format o) BATCH_DONE $RunName" | Add-Content $status
