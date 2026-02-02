import os

def pytest_sessionstart(session):
    # Ensure watchlists are isolated for authenticated users across all tests
    os.environ['WATCHLIST_TEST_ISOLATION'] = '1'

# Moved to unified tests folder
