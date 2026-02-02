import sqlite3
import os

def populate_stats_json():
    db_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "../data/stock.db"))
    print(f"Populating 'stats_json' column in database at: {db_path}")

    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Update rows where 'stats_json' is NULL
        cursor.execute("UPDATE stock_narratives SET stats_json = '{}' WHERE stats_json IS NULL")
        conn.commit()

        print(f"Updated {cursor.rowcount} rows with default value in 'stats_json' column.")

    except sqlite3.Error as e:
        print(f"SQLite error: {e}")

    finally:
        if conn:
            conn.close()

if __name__ == "__main__":
    populate_stats_json()