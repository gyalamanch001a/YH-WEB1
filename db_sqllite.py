#!/usr/bin/env python3
"""Print a few rows for a ticker from stock_candles."""

import argparse
import sqlite3
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Show sample candles for a ticker")
    parser.add_argument("--ticker", "-t", required=True, help="Ticker symbol (e.g., NVDA)")
    parser.add_argument("--limit", "-n", type=int, default=5, help="Rows to show (default: 5)")
    parser.add_argument(
        "--db", "-d", default="data/stock.db", help="Path to SQLite DB (default: data/stock.db)"
    )
    args = parser.parse_args()

    db_path = Path(args.db)
    if not db_path.exists():
        print(f"Database not found: {db_path}", file=sys.stderr)
        return 1

    ticker = args.ticker.strip().upper()
    limit = max(1, args.limit)

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute(
        "SELECT ticker, ts, close FROM stock_candles WHERE ticker = ? ORDER BY ts DESC LIMIT ?",
        (ticker, limit),
    )
    rows = cur.fetchall()
    for r in rows:
        print(r)
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())