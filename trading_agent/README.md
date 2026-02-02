# Trading Agent Scaffold

A modular, event-driven trading agent architecture (mock data) demonstrating:
- Async data ingestion
- Feature engineering pipeline
- Pluggable strategies with ensemble router
- Portfolio + basic risk + position sizing
- Paper execution with slippage simulation

## Structure
```
trading_agent/
  config/settings.py       # Environment & risk config
  src/
    main.py                # Bootstrap async loop
    data_fetcher.py        # Polls provider and emits candles
    feature_pipeline.py    # Builds rolling indicators → feature vectors
    agent/
      event_bus.py         # Async pub/sub
      agent_core.py        # Lifecycle coordinator
      signal_processor.py  # From features → signal → order/fill
    strategy/
      base.py
      momentum_breakout.py
      ensemble_router.py
    portfolio/
      state.py
      risk.py
      position_sizer.py
    execution/
      paper_broker.py
  requirements.txt
```

## Quick Start
```powershell
python -m venv .venv
. .venv/Scripts/Activate.ps1
pip install -r trading_agent/requirements.txt
python -m trading_agent.src.main
```
You should see no output unless you add prints; add a temporary subscription:
```python
# (inside main.py before agent.start())
bus.subscribe("execution.fill", lambda f: print("FILL", f))
```

## Extending
- Add new strategies in `strategy/` implementing `on_features`.
- Add sentiment: subscribe to `market.candle`, compute sentiment score, merge into feature dict.
- Real data: replace `MockProvider` with API client that returns OHLCV.
- Backtest: build a historical loop publishing historical candles in time order.

## Risk Notes
Current sizing risk model is simplistic (notional only). Enhance with:
- Stop distance based on ATR
- Max sector exposure
- Daily loss limit & kill switch

## License
MIT (add a LICENSE file if distributing).
