$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
  throw "Install Python 3.10 or newer"
}
& python ".\supervisor_cli.py" gui
exit $LASTEXITCODE
