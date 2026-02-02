Param(
  [string]$BindHost = "127.0.0.1",
  [int]$Port = 8000,
  [switch]$Open,
  [switch]$Install,
  [switch]$Reload,
  [switch]$NoAccessLog,
  [switch]$Synthetic  # When set, enables synthetic stock data/training mode
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Write-Info($msg) { Write-Host "[INFO] $msg" -ForegroundColor Cyan }
function Write-Warn($msg) { Write-Host "[WARN] $msg" -ForegroundColor Yellow }
function Write-Err($msg) { Write-Host "[ERR ] $msg" -ForegroundColor Red }

try {
  # Change to script directory
  $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
  Set-Location $scriptDir

  # Detect if venv was created under WSL (invalid for Windows)
  $venvCfgPath = Join-Path $scriptDir ".venv/pyvenv.cfg"
  $venvIsWSL = $false
  if (Test-Path $venvCfgPath) {
    $cfg = Get-Content $venvCfgPath -ErrorAction SilentlyContinue
    if ($cfg -match "home\s*=\s*/usr/bin" -or $cfg -match "executable\s*=\s*/usr/bin") {
      $venvIsWSL = $true
      Write-Warn "Detected WSL venv (.venv) pointing to /usr/bin; skipping activation on Windows"
    }
  }
  # Activate venv only if present and not WSL-based
  if (-not $venvIsWSL -and (Test-Path ".venv/Scripts/Activate.ps1")) {
    Write-Info "Activating .venv"
    . .\.venv\Scripts\Activate.ps1
  } elseif (-not (Test-Path ".venv/Scripts/Activate.ps1")) {
    Write-Warn ".venv not found; using system Python"
  }

  # Resolve Python executable (prefer local venv)
  $pythonExe = Join-Path $scriptDir ".venv/Scripts/python.exe"
  if ($venvIsWSL -or -not (Test-Path $pythonExe)) {
    $pythonExe = "python"
    if ($venvIsWSL) {
      Write-Warn "Using system Python (WSL venv is not compatible on Windows)"
    } else {
      Write-Warn "Using system Python on PATH"
    }
  } else {
    Write-Info "Using venv Python: $pythonExe"
  }

  # Ensure requirements (on demand or if uvicorn missing)
  $uvicornOk = $false
  try {
    & $pythonExe -c "import uvicorn,sys;print(uvicorn.__version__)" | Out-Null
    $uvicornOk = $true
  } catch {
    $uvicornOk = $false
  }
  if ($Install -or -not $uvicornOk) {
    if (Test-Path "backend/requirements.txt") {
      Write-Info "Installing/Updating Python packages..."
      & $pythonExe -m pip install -r backend/requirements.txt
    } else {
      Write-Warn "backend/requirements.txt not found; skipping install"
    }
  }

  # Prepare logs directory/files
  if (-not (Test-Path "backend")) { New-Item -ItemType Directory -Path "backend" | Out-Null }
  $outLog = "backend/uvicorn-$Port-out.log"
  $errLog = "backend/uvicorn-$Port-err.log"
  $pidFile = "backend/uvicorn-$Port.pid"

  # Add project root to PYTHONPATH
  $env:PYTHONPATH = "$scriptDir;$env:PYTHONPATH"

  # Build uvicorn args
  $args = @('-m','uvicorn','backend.server:app','--host', $BindHost, '--port', "$Port")
  if ($NoAccessLog) { $args += '--no-access-log' }
  if ($Reload) { $args += '--reload' }

  if ($Synthetic) {
    Write-Info "Enabling synthetic mode (STOCK_SYNTHETIC=1)"
    $env:STOCK_SYNTHETIC = '1'
  }

  Write-Info "Starting server on http://${BindHost}:${Port}"
  $proc = Start-Process -FilePath $pythonExe -ArgumentList $args -RedirectStandardOutput $outLog -RedirectStandardError $errLog -PassThru
  Set-Content -Path $pidFile -Value $proc.Id

  # Wait for health
  $healthUrl = "http://${BindHost}:${Port}/api/health"
  $retries = 40
  $ready = $false
  for ($i=0; $i -lt $retries; $i++) {
    Start-Sleep -Seconds 1
    try {
      $resp = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 2 -Method GET
      if ($resp -and $resp.status -eq 'ok') { $ready = $true; break }
    } catch {
      # keep waiting
    }
    if ($proc.HasExited) {
      Write-Err "Server process exited with code $($proc.ExitCode). See $errLog"
      if (Test-Path $errLog) { Get-Content $errLog -Tail 80 }
      exit 1
    }
  }
  if (-not $ready) {
    Write-Warn "Server didn't report ready within timeout. Check $errLog"
  } else {
    Write-Info "Health: OK"
    if ($Open) {
      Start-Process "http://${BindHost}:${Port}/"
    }
  }
} catch {
  Write-Err $_.Exception.Message
  exit 1
}


