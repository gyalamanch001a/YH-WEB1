Param(
  [ValidateSet('mock','openai')]
  [string]$Provider = 'mock',
  [string]$Model = ''
)

$ErrorActionPreference = 'Stop'

$body = @{ provider = $Provider }
if ($Model -and $Provider -eq 'openai') { $body.model = $Model }
$json = $body | ConvertTo-Json -Compress

Write-Host "POST /api/admin/llm -> $Provider $Model" -ForegroundColor Cyan
try {
  $resp = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/admin/llm' -Method Post -ContentType 'application/json' -Body $json -TimeoutSec 10
  $resp | ConvertTo-Json -Depth 4
} catch {
  Write-Host $_.Exception.Message -ForegroundColor Red
  if ($_.ErrorDetails.Message) { Write-Host $_.ErrorDetails.Message }
}

Write-Host "---" -ForegroundColor DarkGray
Write-Host "GET  /api/health" -ForegroundColor Cyan
try {
  $get = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/health' -Method Get -TimeoutSec 10
  $get | ConvertTo-Json -Depth 4
} catch {
  Write-Host $_.Exception.Message -ForegroundColor Red
  if ($_.ErrorDetails.Message) { Write-Host $_.ErrorDetails.Message }
}