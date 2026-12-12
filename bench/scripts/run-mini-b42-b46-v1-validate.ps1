param(
    [ValidatePattern('^[a-zA-Z0-9_-]+$')]
    [string]$RunName = ('mini-b42-b46-v1-validate-' + (Get-Date -Format 'yyyyMMdd-HHmmss')),
    [ValidateSet(2,10)][int]$TaskCount = 2,
    [string[]]$InstanceIds = @(),
    [switch]$WithoutRepairController,
    [switch]$PlanOnly,
    [switch]$Evaluate
)
if ($TaskCount -eq 2 -and $InstanceIds.Count -eq 0) {
    $InstanceIds = @('marshmallow-code__marshmallow-1359','pydicom__pydicom-901')
}
& D:\projects\nlp\bench\scripts\run-b42-stage2-250.ps1 -RunName $RunName -Arm b42 -Variant issue_graph `
    -TaskCount $TaskCount -InstanceIds $InstanceIds -CContext -WithRepairController:(!$WithoutRepairController) `
    -PlanOnly:$PlanOnly -Evaluate:$Evaluate
