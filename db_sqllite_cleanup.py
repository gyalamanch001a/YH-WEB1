#!/usr/bin/env python3
"""Delete all rows for a ticker from stock_candles and stock_predictions."""

import argparse
import sqlite3
import sys
from pathlib import Path


def main() -> int:
	parser = argparse.ArgumentParser(
		description="Delete a ticker's rows from stock_candles and stock_predictions"
	)
	parser.add_argument("--ticker", "-t", required=True, help="Ticker symbol (e.g., NVDA)")
	parser.add_argument(
		"--db",
		"-d",
		default="data/stock.db",
		help="Path to SQLite database (default: data/stock.db)",
	)
	args = parser.parse_args()

	db_path = Path(args.db)
	if not db_path.exists():
		print(f"Database not found: {db_path}", file=sys.stderr)
		return 1

	ticker = args.ticker.strip().upper()
	if not ticker:
		print("Ticker is empty after stripping.", file=sys.stderr)
		return 1

	conn = sqlite3.connect(db_path)
	cur = conn.cursor()
	total_deleted = 0
	for table in ("stock_candles", "stock_predictions"):
		cur.execute(f"DELETE FROM {table} WHERE ticker=?", (ticker,))
		if cur.rowcount and cur.rowcount > 0:
			total_deleted += cur.rowcount
	conn.commit()
	conn.close()

	print(f"Deleted {total_deleted} rows for {ticker} from {db_path}")
	return 0


if __name__ == "__main__":
	sys.exit(main())