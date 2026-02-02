from __future__ import annotations
import matplotlib
matplotlib.use("Agg")  # headless-safe; switch to TkAgg in GUI runtime
import matplotlib.pyplot as plt
import pandas as pd
from typing import List

PLOTABLE = ["SMA20","EMA20","RSI14","BOLL_M","BOLL_U","BOLL_L","MACD","MACD_SIGNAL","MACD_HIST"]

class PlotBuildError(Exception):
    pass

def build_price_figure(df: pd.DataFrame, indicators: List[str]):
    if df is None or df.empty:
        raise PlotBuildError("No data to plot")
    fig, ax_price = plt.subplots(figsize=(10,4))
    ax_price.plot(df.index, df["Close"], label="Close", color="#1f77b4")
    for ind in indicators:
        if ind == "SMA20" and "SMA20" in df:
            ax_price.plot(df.index, df["SMA20"], label="SMA20", linewidth=1)
        elif ind == "EMA20" and "EMA20" in df:
            ax_price.plot(df.index, df["EMA20"], label="EMA20", linewidth=1)
        elif ind == "BOLL" and {"BOLL_M","BOLL_U","BOLL_L"}.issubset(df.columns):
            ax_price.plot(df.index, df["BOLL_M"], label="Boll Mid", linewidth=0.8, color="#888")
            ax_price.fill_between(df.index, df["BOLL_L"], df["BOLL_U"], alpha=0.15, color="#aaa")
    ax_price.legend(loc="upper left", fontsize=8)
    fig.tight_layout()
    return fig

__all__ = ["build_price_figure", "PlotBuildError"]
