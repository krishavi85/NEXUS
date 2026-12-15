# Current-user logon startup only. No elevated rights or credentials required.
$ErrorActionPreference = "Stop"
$runner = Join-Path $PSScriptRoot "run-worker.ps1"
if (-not (Test-Path -LiteralPath $runner)) { throw "Missing worker script" }
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
  throw "Python must be on PATH before enabling startup"
}
$runKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
$name = "ClaudeChatGPTBridgeSupervisor"
$command = 'powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy RemoteSigned -File "' + $runner + '"'
New-Item -Path $runKey -Force | Out-Null
New-ItemProperty -Path $runKey -Name $name -Value $command -PropertyType String -Force | Out-Null
Write-Host "Installed user-logon startup for local deterministic supervisor." -ForegroundColor Green
Write-Host "Logs: $env:USERPROFILE\.claude-chatgpt-bridge\worker.log"
Write-Host "Only owner-approved tasks are executed. No API is configured by this script."
