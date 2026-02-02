import sqlite3
import os

def verify_and_add_timeframe():
    db_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "../data/stock.db"))
    print(f"Verifying database at: {db_path}")

    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Check if the 'timeframe' column exists
        cursor.execute("PRAGMA table_info(stock_narratives)")
        columns = [column[1] for column in cursor.fetchall()]

        if 'timeframe' not in columns:
            print("Column 'timeframe' does not exist. Adding it...")
            cursor.execute("ALTER TABLE stock_narratives ADD COLUMN timeframe TEXT")
            conn.commit()
            print("Column 'timeframe' added successfully.")
        else:
            print("Column 'timeframe' already exists.")

    except sqlite3.Error as e:
        print(f"SQLite error: {e}")

    finally:
        if conn:
            conn.close()

if __name__ == "__main__":
    verify_and_add_timeframe()