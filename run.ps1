# RedHarvest - local launcher for Windows (PowerShell)
#   .\run.ps1              create .venv if missing, install deps, serve UI + API
#   .\run.ps1 collect      run one collection cycle and exit
#   .\run.ps1 test         run the smoke test suite (if present)
# Environment overrides: REDHARVEST_HOST, REDHARVEST_PORT, GITHUB_TOKEN, REDHARVEST_LLM_API_KEY
param(
  [Parameter(Position = 0)]
  [string]$Command = "serve",
  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$Rest = @()
)

# Native tools (pip, uvicorn, collectors) write to stderr. "Continue" keeps
# Windows PowerShell 5.1 from treating that as terminating when output is
# redirected; exit codes are propagated explicitly below.
$ErrorActionPreference = "Continue"
Set-Location -Path $PSScriptRoot
$env:PYTHONUTF8 = "1"

# Optional local env file (GITHUB_TOKEN, REDHARVEST_LLM_API_KEY, ...)
$envFile = Join-Path $PSScriptRoot ".env"
if (Test-Path $envFile) {
  Get-Content $envFile | ForEach-Object {
    $line = $_.Trim()
    if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
      $kv = $line.Split("=", 2)
      if (-not (Test-Path "Env:$($kv[0].Trim())")) {
        [Environment]::SetEnvironmentVariable($kv[0].Trim(), $kv[1].Trim(), "Process")
      }
    }
  }
}

$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
  Write-Host "[redharvest] creating virtualenv in .venv"
  python -m venv .venv
  if ($LASTEXITCODE -ne 0) { throw "python -m venv failed (need Python 3.10+ on PATH)" }
}

& $venvPy -c "import fastapi, uvicorn, httpx, yaml, feedparser, bs4, dateutil, webview" 2>$null
if ($LASTEXITCODE -ne 0) {
  Write-Host "[redharvest] installing requirements"
  & $venvPy -m pip install --quiet --disable-pip-version-check -r requirements.txt
  if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
}

switch ($Command) {
  "collect" {
    & $venvPy (Join-Path $PSScriptRoot "scripts\collect.py") @Rest
    exit $LASTEXITCODE
  }
  "test" {
    & $venvPy (Join-Path $PSScriptRoot "scripts\smoke_test.py") @Rest
    exit $LASTEXITCODE
  }
  "serve" {
    $settings = & $venvPy -c "from core.config import app_settings; s=app_settings(); print(s['host']); print(s['port'])"
    $hostAddr = if ($env:REDHARVEST_HOST) { $env:REDHARVEST_HOST } else { $settings[0] }
    $portNum  = if ($env:REDHARVEST_PORT) { $env:REDHARVEST_PORT } else { $settings[1] }
    Write-Host "[redharvest] serving on http://${hostAddr}:${portNum}"
    & $venvPy -m uvicorn web.server:app --host $hostAddr --port $portNum @Rest
    exit $LASTEXITCODE
  }
  "web" {
    $settings = & $venvPy -c "from core.config import app_settings; s=app_settings(); print(s['host']); print(s['port'])"
    & $venvPy -m uvicorn web.server:app --host $settings[0] --port $settings[1] @Rest
    exit $LASTEXITCODE
  }
  default {
    & $venvPy $Command @Rest
    exit $LASTEXITCODE
  }
}
