import sqlite3
import os

def verify_and_add_stats_json():
    db_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "../data/stock.db"))
    print(f"Verifying database at: {db_path}")

    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Check if the 'stats_json' column exists
        cursor.execute("PRAGMA table_info(stock_narratives)")
        columns = [column[1] for column in cursor.fetchall()]

        if 'stats_json' not in columns:
            print("Column 'stats_json' does not exist. Adding it...")
            cursor.execute("ALTER TABLE stock_narratives ADD COLUMN stats_json TEXT")
            conn.commit()
            print("Column 'stats_json' added successfully.")
        else:
            print("Column 'stats_json' already exists.")

    except sqlite3.Error as e:
        print(f"SQLite error: {e}")

    finally:
        if conn:
            conn.close()

if __name__ == "__main__":
    verify_and_add_stats_json()