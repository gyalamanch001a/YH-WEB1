Param(
  [int]$Port = 8004
)

$body = @{
  tickers = @('AAPL','MSFT','NVDA','AMD','META','TSLA')
  price_min = 5
  price_max = 500
  rsi_min = 40
  rsi_max = 80
  vol_factor_min = 1.0
  min_avg_volume = 200000
  breakout_lookback = 20
  top_n = 3
  min_range_pct = 0.05
} | ConvertTo-Json

Invoke-WebRequest -Uri "http://127.0.0.1:$Port/api/scan-to-setups" -Method POST -ContentType 'application/json' -Body $body -UseBasicParsing | Select-Object -ExpandProperty Content
