Param(
  [string]$Url = 'http://127.0.0.1:8000/api/admin/weights',
  [double]$VolSurge = 0.33,
  [double]$Breakout = 0.27
)

$ErrorActionPreference = 'Stop'

# Build JSON payload safely in PowerShell
$payload = @{ weights = @{ vol_surge = $VolSurge; breakout = $Breakout } } | ConvertTo-Json -Compress

Write-Host "POST $Url" -ForegroundColor Cyan
try {
  $resp = Invoke-RestMethod -Uri $Url -Method Post -Body $payload -ContentType 'application/json' -TimeoutSec 10
  $resp | ConvertTo-Json -Depth 4
} catch {
  Write-Host $_.Exception.Message -ForegroundColor Red
  if ($_.ErrorDetails.Message) { Write-Host $_.ErrorDetails.Message }
}

Write-Host "---" -ForegroundColor DarkGray

Write-Host "GET  $Url" -ForegroundColor Cyan
try {
  $get = Invoke-RestMethod -Uri $Url -Method Get -TimeoutSec 10
  $get | ConvertTo-Json -Depth 4
} catch {
  Write-Host $_.Exception.Message -ForegroundColor Red
  if ($_.ErrorDetails.Message) { Write-Host $_.ErrorDetails.Message }
}