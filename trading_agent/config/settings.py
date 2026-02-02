from pydantic import BaseSettings, Field
from typing import List, Optional

class Settings(BaseSettings):
    symbols: List[str] = Field(default_factory=lambda: ["AAPL", "MSFT", "NVDA"])
    poll_interval_sec: int = 30
    bar_interval: str = "1m"  # future use
    risk_per_trade_pct: float = 0.5
    max_portfolio_risk_pct: float = 10.0
    max_open_positions: int = 8
    base_capital: float = 100_000
    paper_trading: bool = True
    slippage_bps: int = 5
    feature_window: int = 50
    sentiment_enabled: bool = True

    class Config:
        env_file = ".env"

settings = Settings()
