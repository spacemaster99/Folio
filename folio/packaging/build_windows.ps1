# Build Folio for Windows: runs the tests, bundles the app with PyInstaller,
# then (if Inno Setup is installed) builds the installer.
#
# Usage, from the project folder in PowerShell:
#     powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
#
# Output:
#     dist\Folio\Folio.exe                 portable app folder
#     dist\installer\Folio-Setup-<ver>.exe installer (needs Inno Setup 6)
#
# Requirements: Python 3.10+ from python.org (64-bit). Optional: Inno Setup 6
# (https://jrsoftware.org/isinfo.php) or `winget install JRSoftware.InnoSetup`.

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Version = (Select-String -Path "folio\__init__.py" -Pattern '__version__\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
Write-Host "Building Folio $Version" -ForegroundColor Cyan

# 1. Clean virtual environment, so only Folio's dependencies get bundled.
if (-not (Test-Path ".venv-build")) {
    if (Get-Command python -ErrorAction SilentlyContinue) { python -m venv .venv-build }
    else { py -3 -m venv .venv-build }
    if ($LASTEXITCODE -ne 0) { throw "Could not create a virtual environment. Is Python installed?" }
}
$Py = ".venv-build\Scripts\python.exe"
& $Py -m pip install --upgrade pip
& $Py -m pip install -e ".[dev]" pyinstaller

# 2. Tests (headless).
$env:QT_QPA_PLATFORM = "offscreen"
& $Py -m pytest -q
if ($LASTEXITCODE -ne 0) { throw "Tests failed" }
Remove-Item Env:QT_QPA_PLATFORM

# 3. Bundle.
& $Py -m PyInstaller --noconfirm --clean packaging\folio.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

# 4. Check the bundled app actually starts and opens a PDF.
$Sample = Join-Path $env:TEMP "folio-smoke.pdf"
$Report = Join-Path $env:TEMP "folio-smoke.txt"
& $Py -c "import pymupdf; d=pymupdf.open(); d.new_page().insert_text((72,72),'smoke'); d.save(r'$Sample')"
Remove-Item $Report -ErrorAction SilentlyContinue
$env:FOLIO_SMOKE_TEST = $Report
$env:QT_QPA_PLATFORM = "offscreen"
$proc = Start-Process -FilePath "dist\Folio\Folio.exe" -ArgumentList "`"$Sample`"" -PassThru
if (-not $proc.WaitForExit(60000)) {
    $proc.Kill()
    throw "Smoke test timed out: the packaged app did not quit within 60 seconds"
}
Remove-Item Env:FOLIO_SMOKE_TEST, Env:QT_QPA_PLATFORM
if (-not (Test-Path $Report) -or -not ((Get-Content $Report) -match "^ok")) {
    throw "Smoke test failed: the packaged app did not open a PDF"
}
Write-Host "Packaged app OK: $(Get-Content $Report)" -ForegroundColor Green

# 5. Installer.
$Iscc = @(
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1

if ($Iscc) {
    & $Iscc "/DAppVersion=$Version" packaging\installer.iss
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
    Write-Host "Installer: dist\installer\Folio-Setup-$Version.exe" -ForegroundColor Green
} else {
    Write-Warning "Inno Setup 6 not found, so no installer was built. The app is in dist\Folio\ (run Folio.exe)."
    Write-Warning "Install it with: winget install JRSoftware.InnoSetup"
}
