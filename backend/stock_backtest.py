from __future__ import annotations
import yfinance as yf
import pandas as pd
from typing import Dict, Any
from .stock_service import enrich, ModelBundle, RandomForestRegressor, logger

# Lightweight backtest similar to GUI version

def run_backtest(symbol: str, years: int = 1):
    try:
        df = yf.download(symbol, period=f"{years}y", interval='1d', progress=False)
        if df.empty:
            return {'symbol': symbol, 'metrics': {}, 'equity': []}
        df = df.rename(columns=str.title)
        equity = 10_000.0
        records = []
        for i in range(120, len(df)-1):
            window = df.iloc[:i].copy()
            enrich(window)
            # train simple models
            shifted = window.copy()
            shifted['TargetHigh'] = shifted['High'].shift(-1)
            shifted['TargetLow'] = shifted['Low'].shift(-1)
            train = shifted.dropna().iloc[-400:]
            feats = [c for c in train.columns if c not in ('High','Low','Open','Adj Close','Volume','TargetHigh','TargetLow') and train[c].notna().all()]
            if len(train) < 60:
                continue
            X = train[feats]
            yH = train['TargetHigh']
            yL = train['TargetLow']
            if X.empty:
                continue
            mh = RandomForestRegressor(n_estimators=40, random_state=13)
            ml = RandomForestRegressor(n_estimators=40, random_state=13)
            mh.fit(X, yH)
            ml.fit(X, yL)
            today = df.iloc[i]
            tomorrow = df.iloc[i+1]
            enriched_today = enrich(df.iloc[:i+1].copy()).tail(1)
            if any(enriched_today[c].isna().any() for c in feats):
                continue
            ph = float(mh.predict(enriched_today[feats])[0])
            pl = float(ml.predict(enriched_today[feats])[0])
            entry = float(today['Close'])
            risk = entry - pl if (entry - pl) > 0 else 0.0
            reward = ph - entry
            take = reward / (risk + 1e-9) >= 1.2 and reward > 0 and risk > 0
            pnl = 0.0
            if take:
                exit_px = float(tomorrow['Close'])
                pnl = exit_px - entry
                equity += pnl
            records.append({'date': today.name, 'equity': equity, 'pnl': pnl})
        if not records:
            return {'symbol': symbol, 'metrics': {}, 'equity': []}
        frame = pd.DataFrame(records)
        eq = frame['equity']
        returns = eq.pct_change().fillna(0)
        cagr = (eq.iloc[-1] / max(eq.iloc[0], 1e-9)) ** (252/len(eq)) - 1 if len(eq) > 10 else 0
        dd = (eq / eq.cummax() - 1).min()
        sharpe = (returns.mean() / (returns.std() + 1e-9)) * (252 ** 0.5)
        hit_rate = (frame['pnl'] > 0).mean()
        metrics = {'CAGR': cagr, 'MaxDrawdown': dd, 'Sharpe': sharpe, 'HitRate': hit_rate, 'Trades': int((frame['pnl']!=0).sum())}
        return {'symbol': symbol, 'metrics': metrics, 'equity': [{'time': r['date'].isoformat(), 'equity': r['equity']} for _, r in frame.iterrows()]}
    except Exception as e:
        logger.exception('Backtest error %s', symbol)
        return {'symbol': symbol, 'metrics': {}, 'equity': []}
