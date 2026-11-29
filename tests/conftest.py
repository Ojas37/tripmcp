"""
Shared pytest fixtures.
"""
import pytest
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from db import init_db, reset_connection, get_connection
from seed import seed_database
import helpers


@pytest.fixture(autouse=True)
def fresh_db(tmp_path):
    """Each test gets a fresh in-memory database."""
    reset_connection()
    helpers._counters.clear()

    # Use a temp file for each test
    db_path = str(tmp_path / "test.db")

    import config
    config.DB_PATH = db_path

    init_db(db_path)
    seed_database()

    yield

    reset_connection()
