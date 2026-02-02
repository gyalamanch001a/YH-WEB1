from __future__ import annotations
import pandas as pd
from typing import Tuple, List
from sklearn.ensemble import RandomForestRegressor

FEATURE_COLS = [
    "Open","High","Low","Close","Volume",
    "SMA20","EMA20","RSI14","MACD","MACD_SIGNAL","MACD_HIST"
]

class HighLowModels:
    def __init__(self, model_high: RandomForestRegressor, model_low: RandomForestRegressor, feature_cols: List[str]):
        self.model_high = model_high
        self.model_low = model_low
        self.feature_cols = feature_cols

    def predict(self, row: pd.DataFrame):
        x = row[self.feature_cols]
        return self.model_high.predict(x)[0], self.model_low.predict(x)[0]

def build_feature_frame(df: pd.DataFrame) -> pd.DataFrame:
    base = df.copy()
    # ensure required columns exist; missing indicators stay NaN
    for col in FEATURE_COLS:
        if col not in base.columns:
            base[col] = float('nan')
    base = base.fillna(method="ffill").fillna(method="bfill")
    return base

def train_high_low(df: pd.DataFrame, window: int = 500) -> HighLowModels | None:
    if df is None or df.empty:
        return None
    data = build_feature_frame(df).tail(window + 2)
    data["target_high"] = data["High"].shift(-1)
    data["target_low"] = data["Low"].shift(-1)
    data = data.dropna()
    if len(data) < 50:
        return None
    X = data[FEATURE_COLS]
    y_high = data["target_high"]
    y_low = data["target_low"]
    mh = RandomForestRegressor(n_estimators=120, max_depth=8, n_jobs=-1, random_state=42)
    ml = RandomForestRegressor(n_estimators=120, max_depth=8, n_jobs=-1, random_state=42)
    mh.fit(X, y_high)
    ml.fit(X, y_low)
    return HighLowModels(mh, ml, FEATURE_COLS)

__all__ = ["train_high_low", "HighLowModels", "build_feature_frame"]
