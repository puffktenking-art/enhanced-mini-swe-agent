param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-zA-Z0-9_-]+$')][string]$RunName,
    [Parameter(Mandatory=$true)][string]$Ids,
    [switch]$Evaluate,
    [switch]$PlanOnly,
    [ValidateRange(1,8)][int]$Workers = 1
)
# Thin wrapper: comma separated instance ids -> V1 + 4.6 entry.
$InstanceIds = @($Ids -split ',' | Where-Object { $_ })
& D:\projects\nlp\bench\scripts\run-b42-stage2-250.ps1 `
    -RunName $RunName -Arm b42 -Variant issue_graph -WithRepairController `
    -InstanceIds $InstanceIds -Workers $Workers -Evaluate:$Evaluate -PlanOnly:$PlanOnly
