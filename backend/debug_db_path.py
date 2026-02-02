import os

def debug_db_path():
    DB_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "../data/stock.db"))
    print(f"Database path: {DB_PATH}")

if __name__ == "__main__":
    debug_db_path()