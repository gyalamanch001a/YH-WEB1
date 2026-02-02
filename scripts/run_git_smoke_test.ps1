Param(
  [int]$Port = 8000,
  [string]$Tests = "chart",
  [string]$Symbol,
  [switch]$NoSynthetic
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# Prefer venv python if available
$venvRoot = Join-Path $PSScriptRoot '..'
$venvScripts = Join-Path (Join-Path $venvRoot '.venv') 'Scripts'
$venvPyCandidate = Join-Path $venvScripts 'python.exe'
$venvResolved = Resolve-Path -Path $venvPyCandidate -ErrorAction SilentlyContinue
if ($venvResolved) {
  $venvPy = $venvResolved.Path
} else {
  $venvPy = 'python'
}

$env:APP_PORT = "$Port"
if (-not $NoSynthetic) { $env:STOCK_SYNTHETIC = '1' } else { $env:STOCK_SYNTHETIC = '0' }
$env:NASDAQ_SCRAPE_DISABLE = '1'
$env:DEV_NO_CACHE = '1'
$env:SMOKE = $Tests
if ($Symbol) { $env:SMOKE_SYMBOL = $Symbol }

& $venvPy (Join-Path $PSScriptRoot 'run_git_smoke_test.py')
exit $LASTEXITCODE
