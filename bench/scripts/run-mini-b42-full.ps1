param(
    [string]$RunName = ('mini-b42-full-' + (Get-Date -Format 'yyyyMMdd-HHmmss')),
    [ValidateRange(1,10)][int]$TaskCount = 1,
    [ValidateSet('both','original','b42')][string]$Arm = 'b42'
)
# The standalone B4.2 CLI uses issue-aware retrieval and graph expansion by default.
& D:\projects\nlp\bench\scripts\run-mini-b42-ten.ps1 -RunName $RunName -TaskCount $TaskCount -Arm $Arm -Variant issue_graph -FullContext
