<#
 NEXUS release build (Windows x64). Reproducible from a clean checkout:
   powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -Clean
 -Clean       recreate the build venv from the hash-pinned lock (pip --require-hashes)
 -Test        build the test-only installer variant that FORCES post-install verification
              to fail (exercises upgrade rollback). Never a release artifact.
 Signing: set NEXUS_SIGN_PFX (+ NEXUS_SIGN_PASSWORD) to a real code-signing certificate;
          otherwise artifacts are explicitly UNSIGNED.
#>
param([switch]$Clean, [switch]$Test, [string]$Python = "py -3.15")
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Venv = Join-Path $Root "build\venv-release"
$Out = Join-Path $Root "build\release"
if ($Test) { $Out = Join-Path $Root "build\release-test" }
$Iscc = Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"
if (-not (Test-Path $Iscc)) { $Iscc = "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" }
if (-not (Test-Path $Iscc)) { throw "Inno Setup 6 (ISCC.exe) not found" }

if ($Clean -or -not (Test-Path "$Venv\Scripts\python.exe")) {
    if (Test-Path $Venv) { Remove-Item -Recurse -Force $Venv }
    Invoke-Expression "$Python -m venv `"$Venv`""
    & "$Venv\Scripts\python.exe" -m pip install --require-hashes -r packaging\requirements-lock.txt
    if ($LASTEXITCODE) { throw "dependency install failed" }
}
$Py = "$Venv\Scripts\python.exe"
$Version = (& $Py -c "from nexus_version import __version__; print(__version__)").Trim()
Write-Host "Building NEXUS $Version"
$Commit = (git rev-parse HEAD).Trim()
$Dirty = if ((git status --porcelain)) { "True" } else { "False" }
if ($Dirty -eq "True") { Write-Warning "Working tree has uncommitted changes; build is stamped dirty." }
Set-Content -Path nexus_build_info.py -Value "COMMIT = `"$Commit`"`r`nDIRTY = $Dirty`r`n" -Encoding ascii

& $Py packaging\make_assets.py
if ($LASTEXITCODE) { throw "asset generation failed" }
Remove-Item -Recurse -Force build\dist, build\work -ErrorAction SilentlyContinue
& $Py -m PyInstaller --noconfirm --distpath build\dist --workpath build\work packaging\nexus.spec
if ($LASTEXITCODE) { throw "PyInstaller failed" }

# The license terms travel with every binary: the installer and the portable ZIP both package build\dist\NEXUS.
Copy-Item LICENSE, THIRD_PARTY_NOTICES.md -Destination build\dist\NEXUS
Copy-Item -Recurse third_party_licenses -Destination build\dist\NEXUS

New-Item -ItemType Directory -Force $Out | Out-Null
$IsccArgs = @("/DAppVersion=$Version", "/DSourceDir=$Root\build\dist\NEXUS", "/O$Out")
if ($Test) { $IsccArgs += "/DFORCE_SELFTEST_FAIL=1"; $IsccArgs += "/FNEXUS-Setup-TESTFAIL-v$Version-x64" }
$Signed = $false
if ($env:NEXUS_SIGN_PFX -and (Test-Path $env:NEXUS_SIGN_PFX)) {
    $IsccArgs += "/DSIGN=1"
    $IsccArgs += "/Snexussign=signtool sign /f `"$($env:NEXUS_SIGN_PFX)`" /p `"$($env:NEXUS_SIGN_PASSWORD)`" /fd sha256 /tr http://timestamp.digicert.com /td sha256 `$f"
    $Signed = $true
}
& $Iscc @IsccArgs packaging\nexus.iss
if ($LASTEXITCODE) { throw "Inno Setup compile failed" }

if (-not $Test) {
    $Zip = Join-Path $Out "NEXUS-v$Version-x64-portable.zip"
    if (Test-Path $Zip) { Remove-Item $Zip }
    Compress-Archive -Path "build\dist\NEXUS\*" -DestinationPath $Zip
}
if (-not $Test) {
    & $Py scripts\verify_release_contents.py $Zip --out (Join-Path $Out "CONTENTS.json")
    if ($LASTEXITCODE) { throw "release contents check failed" }
}
$sums = Get-ChildItem $Out -File | Where-Object { $_.Name -ne "SHA256SUMS.txt" } |
    ForEach-Object { "{0}  {1}" -f (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower(), $_.Name }
$exeHash = "{0}  NEXUS.exe (inside NEXUS-v{1}-x64-portable.zip / installed {{app}})" -f (Get-FileHash "build\dist\NEXUS\NEXUS.exe" -Algorithm SHA256).Hash.ToLower(), $Version
$sums += "build commit: $Commit (dirty tree: $Dirty)"
Set-Content -Path (Join-Path $Out "SHA256SUMS.txt") -Value ($sums + $exeHash) -Encoding ascii
Get-ChildItem $Out | Format-Table Name, Length
foreach ($f in @("build\dist\NEXUS\NEXUS.exe") + (Get-ChildItem $Out -Filter *.exe | ForEach-Object FullName)) {
    $s = Get-AuthenticodeSignature $f
    Write-Host ("Authenticode {0}: {1}" -f (Split-Path $f -Leaf), $s.Status)
}
if (-not $Signed) { Write-Host "NOTE: no signing certificate configured - artifacts are UNSIGNED." }
