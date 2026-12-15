# Test-only installer variants (NEVER release artifacts). They repackage the already-built
# payload (build\dist\NEXUS) under other version numbers to exercise upgrade, downgrade
# protection and failed-upgrade rollback against the real installer logic.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Iscc = @((Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"), "C:\Program Files (x86)\Inno Setup 6\ISCC.exe", "C:\Program Files\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $Iscc) { throw "Inno Setup 6 (ISCC.exe) not found" }
$Out = Join-Path $Root "build\installer-tests"
New-Item -ItemType Directory -Force $Out | Out-Null
$Src = "$Root\build\dist\NEXUS"
& $Iscc "/DAppVersion=0.7.9" "/DSourceDir=$Src" "/O$Out" "/FNEXUS-Setup-TEST-v0.7.9-x64" "$Root\packaging\nexus.iss" | Select-Object -Last 2
if ($LASTEXITCODE) { throw "0.7.9 build failed" }
& $Iscc "/DAppVersion=99.0.1" "/DSourceDir=$Src" "/O$Out" "/DFORCE_SELFTEST_FAIL=1" "/FNEXUS-Setup-TESTFAIL-v99.0.1-x64" "$Root\packaging\nexus.iss" | Select-Object -Last 2
if ($LASTEXITCODE) { throw "99.0.1 testfail build failed" }
& $Iscc "/DAppVersion=99.0.2" "/DSourceDir=$Src" "/O$Out" "/DFORCE_NO_WEBVIEW2=1" "/FNEXUS-Setup-TESTNOWV2-v99.0.2-x64" "$Root\packaging\nexus.iss" | Select-Object -Last 2
if ($LASTEXITCODE) { throw "no-webview2 test build failed" }
Get-ChildItem $Out | Format-Table Name, Length
