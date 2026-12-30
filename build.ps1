# RedHarvest - build a single-file Windows executable: dist\RedHarvest.exe
#   .\build.ps1          create/refresh .venv, install deps + PyInstaller, build
#   .\build.ps1 -Clean   wipe build/ and dist/ first
param([switch]$Clean)

# Native tools (pip, PyInstaller) log progress to stderr. "Continue" keeps
# Windows PowerShell 5.1 from turning that into a terminating error when
# output is redirected; each native call checks $LASTEXITCODE below.
$ErrorActionPreference = "Continue"
Set-Location -Path $PSScriptRoot
$env:PYTHONUTF8 = "1"

$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
  Write-Host "[redharvest] creating virtualenv in .venv"
  python -m venv .venv
  if ($LASTEXITCODE -ne 0) { throw "python -m venv failed (need Python 3.10+ on PATH)" }
}

& $venvPy -m pip install --quiet --disable-pip-version-check -r requirements.txt -r requirements-build.txt
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

if ($Clean) {
  Remove-Item build, dist -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host "[redharvest] building dist\RedHarvest.exe (PyInstaller one-file)"
& $venvPy -m PyInstaller redharvest.spec --noconfirm --clean
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed" }

$exe = Join-Path $PSScriptRoot "dist\RedHarvest.exe"
if (-not (Test-Path $exe)) { throw "build finished but $exe is missing" }
$mb = [math]::Round((Get-Item $exe).Length / 1MB, 1)
Write-Host "[redharvest] built $exe ($mb MB)"
Write-Host "[redharvest] smoke test: python scripts\exe_smoke_test.py dist\RedHarvest.exe"
