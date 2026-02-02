import sqlite3
import logging

logger = logging.getLogger(__name__)

class Database:
    def __init__(self, db_path):
        self.db_path = db_path

    def get_conn(self):
        return sqlite3.connect(self.db_path)

    def init_db(self):
        with self.get_conn() as conn:
            cur = conn.cursor()
            try:
                cur.execute("""
                CREATE TABLE IF NOT EXISTS stock_predictions (
                    ticker TEXT PRIMARY KEY,
                    last_close REAL,
                    prev_close REAL,
                    pred_high REAL,
                    pred_low REAL,
                    entry REAL,
                    exit REAL,
                    stop_loss REAL,
                    rsi14 REAL,
                    atr14 REAL,
                    err_high REAL,
                    err_low REAL,
                    mae_high REAL,
                    mae_low REAL,
                    err_count INTEGER,
                    pred_for_ts INTEGER,
                    updated_at TEXT
                )""")
                cur.execute("""
                CREATE TABLE IF NOT EXISTS stock_candles (
                    ticker TEXT NOT NULL,
                    ts INTEGER NOT NULL,
                    open REAL,
                    high REAL,
                    low REAL,
                    close REAL,
                    volume REAL
                )""")
                conn.commit()
            except Exception as e:
                logger.warning("Database initialization failed: %s", e)
