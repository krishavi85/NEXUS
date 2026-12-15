$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$state = Join-Path $env:USERPROFILE ".claude-chatgpt-bridge"
New-Item -ItemType Directory -Path $state -Force | Out-Null
$log = Join-Path $state "worker.log"
Set-Location -LiteralPath $repo
"[START] $(Get-Date -Format o)" | Out-File -FilePath $log -Append -Encoding UTF8
& python ".\supervisor_cli.py" work --loop --reviewer local *>> $log
