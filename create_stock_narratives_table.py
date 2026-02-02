#!/usr/bin/env python3
"""Create the stock_narratives table in the SQLite database."""

import sqlite3
import sys
from pathlib import Path

def main() -> int:
    db_path = Path("data/stock.db")
    if not db_path.exists():
        print(f"Database not found: {db_path}", file=sys.stderr)
        return 1

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    # Create/upgrade the stock_narratives table to the latest schema
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS stock_narratives (
            stock_symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            narrative TEXT,
            stats_json TEXT,
            updated_at TEXT,
            PRIMARY KEY (stock_symbol, timeframe)
        );
        """
    )
    cur.execute("PRAGMA table_info(stock_narratives)")
    cols = {row[1] for row in cur.fetchall()}

    def ensure_column(name: str, ddl: str):
        if name not in cols:
            cur.execute(ddl)
            cols.add(name)

    ensure_column('stock_symbol', "ALTER TABLE stock_narratives ADD COLUMN stock_symbol TEXT")
    ensure_column('timeframe', "ALTER TABLE stock_narratives ADD COLUMN timeframe TEXT")
    ensure_column('narrative', "ALTER TABLE stock_narratives ADD COLUMN narrative TEXT")
    ensure_column('stats_json', "ALTER TABLE stock_narratives ADD COLUMN stats_json TEXT")
    ensure_column('updated_at', "ALTER TABLE stock_narratives ADD COLUMN updated_at TEXT")

    if 'stock_symbol' in cols and 'ticker' in cols:
        cur.execute(
            """
            UPDATE stock_narratives
            SET stock_symbol = COALESCE(stock_symbol, ticker)
            WHERE ticker IS NOT NULL AND (stock_symbol IS NULL OR stock_symbol='')
            """
        )
    if 'timeframe' in cols:
        cur.execute("UPDATE stock_narratives SET timeframe = COALESCE(NULLIF(timeframe,''), '1d')")
    if 'stats_json' in cols:
        cur.execute("UPDATE stock_narratives SET stats_json = COALESCE(stats_json, '{}')")
    if 'updated_at' in cols:
        cur.execute("UPDATE stock_narratives SET updated_at = COALESCE(updated_at, datetime('now'))")

    cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_stock_narratives_symbol_tf ON stock_narratives(stock_symbol, timeframe)")

    print("Table 'stock_narratives' ensured/updated successfully.")

    conn.commit()
    conn.close()
    return 0

if __name__ == "__main__":
    sys.exit(main())