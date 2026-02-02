# Stock GUI App (Enhanced)

Implements improvements 1–8: logging, CSV management via pandas, dynamic indicators, model training optimization, safe plotting, progress feedback, completed Treeview GUI.

## Features
- Add/remove tickers persisted to `data/tickers.csv`.
- Fetch 6 months of daily data (yfinance) per ticker.
- Select indicators (SMA20, EMA20, RSI14, Bollinger, MACD) — only computed if selected.
- Train RandomForest models for next-day High/Low prediction (simplified example).
- Display prediction and last close in a Treeview.
- Threaded training with progress bar (non-blocking UI).
- Plot with chosen indicators; figures closed after embed to prevent memory leaks.

## Layout
```
stock_gui_app/
  app/
    util/logging_config.py
    services/tickers.py
    indicators/core.py
    models/trainer.py
    ui/plotting.py
    ui/main_app.py
  requirements.txt
```

## Quick Start (Windows PowerShell)
```powershell
python -m venv .venv
. .venv/Scripts/Activate.ps1
pip install -r stock_gui_app/requirements.txt
python -m stock_gui_app.app.ui.main_app
```

## Extending
- Integrate backtesting: create `backtest/engine.py` iterating historical bars and reusing `train_high_low` periodically.
- Alerts: add an `alerts.py` service that inspects predictions or live prices and spawns a popup.
- Sentiment: fetch news sentiment and add as an extra feature column before training.

## Notes
This scaffold is intentionally minimal for clarity; feature engineering and model evaluation should be expanded for production use.
