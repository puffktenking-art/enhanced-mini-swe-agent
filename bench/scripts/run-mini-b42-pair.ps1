param([string]$RunName = ('mini-b42-pair-' + (Get-Date -Format 'yyyyMMdd-HHmmss')))
$ErrorActionPreference = 'Stop'
. D:\projects\nlp\activate-nlp.ps1
$env:PYTHONPATH = 'D:\projects\nlp\mini-swe-agent\src'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:MSWEA_SILENT_STARTUP = '1'
$env:LITELLM_LOCAL_MODEL_COST_MAP = 'True'
$env:MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT = '1'
$runRoot = Join-Path 'D:\projects\nlp\bench\runs' $RunName
New-Item -ItemType Directory -Path $runRoot -ErrorAction Stop | Out-Null
$python = 'D:\projects\nlp\conda\envs\nlp\python.exe'
$task = 'D:\projects\nlp\benchmark-dev\pydicom__pydicom-1694\task.json'
$repo = 'D:\projects\nlp\benchmark-dev\pydicom__pydicom-1694\repo'
$image = 'swebench/sweb.eval.x86_64.pydicom_1776_pydicom-1694:latest'
foreach ($arm in @('original', 'b42')) {
    $runArgs = @('-B', '-m', 'minisweagent.run.benchmarks.b42_local', $task, $repo,
        (Join-Path $runRoot $arm), '--docker-image', $image,
        '--model', 'openai/gpt-4.1-mini-2025-04-14', '--steps', '20', '--cost-limit', '0.15')
    if ($arm -eq 'b42') { $runArgs += '--with-retrieval' }
    "$(Get-Date -Format o) START $arm" | Add-Content (Join-Path $runRoot 'status.log')
    & $python @runArgs *> (Join-Path $runRoot "$arm.log")
    "$(Get-Date -Format o) END $arm process_exit=$LASTEXITCODE" | Add-Content (Join-Path $runRoot 'status.log')
}
'Pair finished; check trajectory exit_status and evaluate patches before claiming success.' |
    Add-Content (Join-Path $runRoot 'status.log')
