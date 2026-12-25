param(
    [ValidateSet('check','test','replay','replay-46','audit','locate','locate-v2','docker','opencode-models','sophnet-models','run','mini','mini-check','swe','swe-check','mini-compare','dev-compare','grade','report')][string]$Action='check',
    [ValidateSet('basic','search','loop','full')][string]$Profile='full',
    [ValidateSet('v0','plain','b','hybrid','hybrid-v2','v2-qual','v2-diff','v2-lite46','bc','abc','full')][string]$Variant='full',
    [ValidateSet('dev','first30','second30')][string]$Split='dev',
    [ValidateSet('dev','test')][string]$Dataset='dev',
    [string]$Data,
    [ValidateSet('deepseek','openai','opencode','sophnet','direct')][string]$ApiProvider='direct',
    [string]$Model='',
    [string]$Enable='',
    [string]$Disable='',
    [string]$Task,
    [string]$Tasks='',
    [switch]$AllDev,
    [int]$MaxChecks=0,
    [int]$StepLimit=0,
    [switch]$MatchedTransport,
    [double]$BatchCny=0,
    [string]$RunName,
    [string]$Baseline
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
    if ($Action -in @('grade','report','mini-compare','dev-compare') -and $RunName -notmatch '^\d{8}-\d{6}-\d{6}-(full|loop|basic|search|mini|swe)$') {
        throw 'Supply -RunName with the folder name printed by run.'
    }
    switch ($Action) {
        'check'  {
            $cli = @('-B','run.py','--profile',$Profile,'--variant',$Variant,'--api-provider',$ApiProvider)
            if ($Model) { $cli += @('--model',$Model) }
            if ($Data) { $cli += @('--data',$Data) }
            if ($Dataset -eq 'test') { $cli += @('--dataset-split','test') }
            if ($Enable) { $cli += @('--enable',$Enable) }
            if ($Disable) { $cli += @('--disable',$Disable) }
            if ($Task) { $cli += @('--task',$Task) }
            if ($Tasks) { $cli += @('--tasks',$Tasks) }
            if ($AllDev) { $cli += @('--all-dev') }
            if ($MaxChecks -gt 0) { $cli += @('--max-checks',$MaxChecks) }
            if ($StepLimit -gt 0) { $cli += @('--step-limit',$StepLimit) }
            if ($BatchCny -gt 0) { $cli += @('--batch-cny',$BatchCny) }
            & $python @cli
        }
        'test'   { & $python -B -m pytest -q --basetemp (Join-Path $env:TEMP ('pytest-'+[guid]::NewGuid().ToString('N'))) }
        'replay' { & $python -B scripts/replay_verify.py }
        'replay-46' { & $python -B scripts/replay_lite46.py }
        'audit'  { & $python -B scripts/audit_runs.py }
        'locate' { & $python -B scripts/compare_navigation.py }
        'locate-v2' { & $python -B scripts/compare_v2.py --split $Split }
        'docker' { & $python -B scripts/check_env.py --docker }
        'opencode-models' { & $python -B -c "import sys,tomllib,httpx; sys.path.insert(0,'src'); from pathlib import Path; from a7lite.responses import read_opencode_key; root=Path.cwd(); cfg=tomllib.loads((root.parent/'config'/'opencode-go'/'config.toml').read_text(encoding='utf-8-sig')); key=read_opencode_key(root); r=httpx.get(cfg['base_url'].rstrip('/')+'/models',headers={'Authorization':'Bearer '+key},timeout=20); print('HTTP',r.status_code); print('\n'.join(sorted(m['id'] for m in r.json().get('data',[]))) if r.status_code==200 else r.text[:400])" }
        'sophnet-models' { & $python -B -c "import sys,tomllib; sys.path.insert(0,'src'); from pathlib import Path; from a7lite.responses import read_sophnet_key,resolve_auto_model; root=Path.cwd(); cfg=tomllib.loads((root.parent/'config'/'sophnet'/'config.toml').read_text(encoding='utf-8-sig')); cfg['api_base']=cfg['base_url']; key=read_sophnet_key(root); chosen,models=resolve_auto_model(cfg,key); print('Auto-selected:',chosen); print('All permitted models:\n'+'\n'.join(models))" }
        'run'    {
            $cli = @('-B','run.py','--live','--profile',$Profile,'--variant',$Variant,'--api-provider',$ApiProvider)
            if ($Model) { $cli += @('--model',$Model) }
            if ($Data) { $cli += @('--data',$Data) }
            if ($Dataset -eq 'test') { $cli += @('--dataset-split','test') }
            if ($Enable) { $cli += @('--enable',$Enable) }
            if ($Disable) { $cli += @('--disable',$Disable) }
            if ($Task) { $cli += @('--task',$Task) }
            if ($Tasks) { $cli += @('--tasks',$Tasks) }
            if ($AllDev) { $cli += @('--all-dev') }
            if ($MaxChecks -gt 0) { $cli += @('--max-checks',$MaxChecks) }
            if ($StepLimit -gt 0) { $cli += @('--step-limit',$StepLimit) }
            if ($BatchCny -gt 0) { $cli += @('--batch-cny',$BatchCny) }
            & $python @cli
        }
        { $_ -in @('mini','mini-check') } {
            $cli = @('-B','scripts/run_mini_dev.py','--api-provider',$ApiProvider)
            if ($Model) { $cli += @('--model',$Model) }
            if ($Data) { $cli += @('--data',$Data) }
            if ($Dataset -eq 'test') { $cli += @('--dataset-split','test') }
            if ($Action -eq 'mini') { $cli += '--live' }
            if ($MatchedTransport) { $cli += '--matched-transport' }
            if ($PSBoundParameters.ContainsKey('Variant') -and $Variant -ne 'hybrid-v2') {
                throw 'For plain mini omit -Variant. Only -Variant hybrid-v2 is supported on mini.'
            }
            if ($Enable -or $Disable -or $MaxChecks) { throw 'mini uses -StepLimit, not A7-Lite module flags.' }
            if ($Variant -eq 'hybrid-v2') { $cli += '--hybrid-v2' }
            if ($Baseline) { $cli += @('--baseline',$Baseline) }
            if ($Task) { $cli += @('--task',$Task) }
            if ($Tasks) { $cli += @('--tasks',$Tasks) }
            if ($AllDev) { $cli += @('--all-dev') }
            if ($StepLimit -gt 0) { $cli += @('--step-limit',$StepLimit) }
            if ($BatchCny -gt 0) { $cli += @('--batch-cny',$BatchCny) }
            & $python @cli
        }
        { $_ -in @('swe','swe-check') } {
            if ($ApiProvider -ne 'sophnet' -or !$Model -or $Model -eq 'auto') {
                throw 'SWE uses -ApiProvider sophnet and an explicit -Model.'
            }
            if (!$Tasks -or ($Data -and $Data -ne '../benchmark-test30-all') -or ($Dataset -eq 'test' -and !$Data)) {
                throw 'Use prepared benchmark-dev IDs or the fixed -MatchedPilot cohort.'
            }
            $cli = @('-B','scripts/run_swe_dev.py','--model',$Model,'--tasks',$Tasks)
            if ($Data) { $cli += @('--data',$Data,'--dataset-split',$Dataset) }
            if ($StepLimit -gt 0) { $cli += @('--step-limit',$StepLimit) }
            if ($BatchCny -gt 0) { $cli += @('--batch-cny',$BatchCny) }
            if ($Action -eq 'swe-check') { & $python @cli; break }
            $runtime = Join-Path (Split-Path -Parent $PSScriptRoot) 'A7_runtime/swe-agent-venv/bin/python'
            if (!(Test-Path -LiteralPath $runtime)) { throw 'SWE-agent WSL environment is missing. See reports/algo-l1-matched.md.' }
            $previousWslEnv = $env:WSLENV
            try {
                $env:WSLENV = (@($previousWslEnv, 'A7_IMAGE_TAG', 'SOPHNET_API_KEY') | Where-Object { $_ }) -join ':'
                & wsl.exe -d docker-d -- env PYTHONDONTWRITEBYTECODE=1 LITELLM_LOCAL_MODEL_COST_MAP=True TMPDIR=../A7-Lite/tmp XDG_CACHE_HOME=../A7-Lite/tmp/cache ../A7_runtime/swe-agent-venv/bin/python @cli --live
            } finally {
                $env:WSLENV = $previousWslEnv
            }
        }
        'mini-compare' {
            $cli = @('-B','scripts/mini_pair.py',$RunName)
            if ($Baseline) { $cli += @('--baseline',$Baseline) }
            & $python @cli
        }
        'dev-compare' {
            if (-not $Baseline) { throw 'Supply -Baseline with the graded mini run folder name.' }
            & $python -B scripts/compare_dev23.py $RunName --baseline $Baseline
        }
        'grade'  {
            & wsl.exe -d docker-d -- bash ./scripts/grade-dev.sh $RunName
            if ($LASTEXITCODE -eq 0) { & $python -B scripts/report.py $RunName }
            if ($LASTEXITCODE -eq 0 -and $RunName -match '-mini$') {
                $settings = Get-Content -LiteralPath "runs/$RunName/settings.json" -Raw -Encoding utf8 | ConvertFrom-Json
                if ($settings.baseline) { & $python -B scripts/mini_pair.py $RunName }
            }
        }
        'report' { & $python -B scripts/report.py $RunName }
    }
    if ($LASTEXITCODE -ne 0) { throw "A7-Lite command failed ($LASTEXITCODE)." }
} finally {
    Set-Location -LiteralPath $before.Path
}
