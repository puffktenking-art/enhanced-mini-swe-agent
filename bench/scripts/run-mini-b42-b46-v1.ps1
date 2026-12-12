param(
    [ValidatePattern('^[a-zA-Z0-9_-]+$')]
    [string]$RunName = ('mini-b42-b46-v1-' + (Get-Date -Format 'yyyyMMdd-HHmmss')),
    [ValidateSet(2,10)][int]$TaskCount = 2,
    [string[]]$InstanceIds = @(),
    [switch]$PlanOnly,
    [switch]$DeduplicateContext,
    [switch]$Evaluate
)
& D:\projects\nlp\bench\scripts\run-b42-stage2-250.ps1 -RunName $RunName -Arm b42 -Variant issue_graph `
    -TaskCount $TaskCount -InstanceIds $InstanceIds -WithRepairController -CContext:(!$DeduplicateContext) `
    -PlanOnly:$PlanOnly -Evaluate:$Evaluate -DeduplicateContext:$DeduplicateContext
