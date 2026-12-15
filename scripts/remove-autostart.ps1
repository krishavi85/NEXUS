$ErrorActionPreference = "Stop"
$runKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
$name = "ClaudeChatGPTBridgeSupervisor"
Remove-ItemProperty -Path $runKey -Name $name -ErrorAction SilentlyContinue
Write-Host "Supervisor logon startup removed. Data and project worktrees preserved."
