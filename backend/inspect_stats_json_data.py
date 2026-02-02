import sqlite3
import os

def inspect_stats_json():
    db_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "../data/stock.db"))
    print(f"Inspecting database at: {db_path}")

    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Check data in the 'stats_json' column
        cursor.execute("SELECT stats_json FROM stock_narratives LIMIT 10")
        rows = cursor.fetchall()

        if rows:
            print("Sample data from 'stats_json' column:")
            for row in rows:
                print(row[0])
        else:
            print("No data found in 'stats_json' column.")

    except sqlite3.Error as e:
        print(f"SQLite error: {e}")

    finally:
        if conn:
            conn.close()

if __name__ == "__main__":
    inspect_stats_json()