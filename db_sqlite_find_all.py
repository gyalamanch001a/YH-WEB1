#!/usr/bin/env python3
"""List distinct tickers across stock_candles and stock_predictions."""

import argparse
import sqlite3
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="List distinct tickers in the database")
    parser.add_argument(
        "--db", "-d", default="data/stock.db", help="Path to SQLite DB (default: data/stock.db)"
    )
    args = parser.parse_args()

    db_path = Path(args.db)
    if not db_path.exists():
        print(f"Database not found: {db_path}", file=sys.stderr)
        return 1

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute(
        """
        SELECT DISTINCT ticker FROM stock_candles
        UNION
        SELECT DISTINCT ticker FROM stock_predictions
        ORDER BY ticker
        """
    )
    rows = cur.fetchall()
    for (t,) in rows:
        print(t)
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())