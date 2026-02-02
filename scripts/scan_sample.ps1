Param(
  [string[]]$Tickers = @('AAPL','MSFT','NVDA'),
  [int]$TopN = 5,
  [double]$PriceMin = 5.0,
  [double]$PriceMax = 500.0,
  [double]$RsiMin = 40,
  [double]$RsiMax = 80,
  [double]$VolFactorMin = 1.0,
  [int]$MinAvgVolume = 200000,
  [int]$BreakoutLookback = 20
)

$ErrorActionPreference = 'Stop'

$body = @{
  tickers = $Tickers
  price_min = $PriceMin
  price_max = $PriceMax
  rsi_min = $RsiMin
  rsi_max = $RsiMax
  vol_factor_min = $VolFactorMin
  min_avg_volume = $MinAvgVolume
  breakout_lookback = $BreakoutLookback
  top_n = $TopN
} | ConvertTo-Json -Compress

Write-Host "POST /api/scan-stocks" -ForegroundColor Cyan
$resp = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/scan-stocks' -Method Post -ContentType 'application/json' -Body $body -TimeoutSec 25

# Print compact table with score ordering (server already returns sorted, but we show it)
$rows = $resp.picks | Sort-Object -Property score -Descending | ForEach-Object {
  [PSCustomObject]@{
    Ticker = $_.ticker
    Score = '{0:n3}' -f ($_.score)
    Price = '{0:n2}' -f ($_.last_price)
    RSI14 = '{0:n1}' -f ($_.rsi14)
    VolX = if ($_.avg_volume_20 -gt 0) { '{0:n2}x' -f (($_.volume)/[double]([math]::Max(1,$_.avg_volume_20))) } else { '-' }
  }
}

$rows | Format-Table -AutoSize
