Param(
  [int]$Port = 8014,
  [string[]]$Tickers,
  [switch]$Relaxed,
  [switch]$KillAfter
)

# Activate venv
& ".\.venv\Scripts\Activate.ps1"

# Start server if not already responding
$needStart = $true
try {
  $r = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/api/health" -UseBasicParsing -TimeoutSec 2
  if($r.StatusCode -eq 200){ $needStart = $false }
} catch {}

$childPid = $null
if($needStart){
  Write-Host "Starting server on port $Port..."
  $pythonExe = ".\.venv\Scripts\python.exe"
  if(-not (Test-Path $pythonExe)){ throw "Python not found at $pythonExe" }
  $pyArgs = @('-m','uvicorn','backend.server:app','--host','127.0.0.1','--port',"$Port")
  $proc = Start-Process -FilePath $pythonExe -ArgumentList $pyArgs -PassThru -WindowStyle Hidden
  $childPid = $proc.Id
}

# Wait for health
for($i=0;$i -lt 30;$i++){
  try {
    $r = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/api/health" -UseBasicParsing -TimeoutSec 2
    if($r.StatusCode -eq 200){ break }
  } catch {}
  Start-Sleep -Seconds 1
}

# Build body
$tick = if($Tickers -and $Tickers.Count -gt 0){ $Tickers } else { @('AAPL','MSFT','NVDA','AMD','META','TSLA') }
if($Relaxed){
  $bodyObj = @{
    tickers = $tick
    price_min = 5
    price_max = 500
    rsi_min = 35
    rsi_max = 85
    vol_factor_min = 0.8
    min_avg_volume = 150000
    breakout_lookback = 10
    top_n = 6
    min_range_pct = 0.03
  }
} else {
  $bodyObj = @{
    tickers = $tick
    price_min = 5
    price_max = 500
    rsi_min = 40
    rsi_max = 80
    vol_factor_min = 1.0
    min_avg_volume = 200000
    breakout_lookback = 20
    top_n = 3
    min_range_pct = 0.05
  }
}
$body = $bodyObj | ConvertTo-Json

# POST
Write-Host "Querying /api/scan-to-setups on port $Port..."
$response = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/api/scan-to-setups" -Method POST -ContentType 'application/json' -Body $body -UseBasicParsing -TimeoutSec 30
$response.Content

# Cleanup
if($KillAfter -and $childPid){
  try { Stop-Process -Id $childPid -Force } catch {}
}
