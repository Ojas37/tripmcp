"""
Database layer — SQLite connection, schema, and transaction helpers.
"""

import sqlite3
import logging
from contextlib import contextmanager
from typing import Optional

from config import DB_PATH

logger = logging.getLogger("trippilot.db")

# ── Schema DDL ───────────────────────────────────────────────────────

SCHEMA = """
CREATE TABLE IF NOT EXISTS trips (
    id TEXT PRIMARY KEY,
    origin TEXT NOT NULL,
    destination TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    budget INTEGER NOT NULL CHECK(budget > 0),
    traveller_count INTEGER NOT NULL DEFAULT 1 CHECK(traveller_count > 0),
    preferences TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS flights (
    id TEXT PRIMARY KEY,
    origin TEXT NOT NULL,
    destination TEXT NOT NULL,
    date TEXT NOT NULL,
    departure_time TEXT NOT NULL,
    arrival_time TEXT NOT NULL,
    airline TEXT NOT NULL,
    price_per_person INTEGER NOT NULL CHECK(price_per_person > 0),
    seats_total INTEGER NOT NULL,
    seats_left INTEGER NOT NULL CHECK(seats_left >= 0),
    tags TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_flights_route_date ON flights(origin, destination, date);

CREATE TABLE IF NOT EXISTS stays (
    id TEXT PRIMARY KEY,
    city TEXT NOT NULL,
    name TEXT NOT NULL,
    area TEXT NOT NULL,
    category TEXT NOT NULL,
    price_per_night INTEGER NOT NULL CHECK(price_per_night > 0),
    rating REAL NOT NULL CHECK(rating >= 1.0 AND rating <= 5.0),
    amenities TEXT NOT NULL DEFAULT '[]',
    rooms_total INTEGER NOT NULL,
    rooms_left INTEGER NOT NULL CHECK(rooms_left >= 0)
);
CREATE INDEX IF NOT EXISTS idx_stays_city ON stays(city);

CREATE TABLE IF NOT EXISTS activities (
    id TEXT PRIMARY KEY,
    city TEXT NOT NULL,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    price_per_person INTEGER NOT NULL CHECK(price_per_person > 0),
    duration_hours REAL NOT NULL,
    slot TEXT NOT NULL,
    available_days TEXT NOT NULL DEFAULT '["mon","tue","wed","thu","fri","sat","sun"]',
    spots_total INTEGER NOT NULL,
    spots_left INTEGER NOT NULL CHECK(spots_left >= 0),
    rating REAL NOT NULL DEFAULT 4.0
);
CREATE INDEX IF NOT EXISTS idx_activities_city ON activities(city, category);

CREATE TABLE IF NOT EXISTS bookings (
    id TEXT PRIMARY KEY,
    trip_id TEXT NOT NULL REFERENCES trips(id),
    item_type TEXT NOT NULL CHECK(item_type IN ('flight','stay','activity')),
    item_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','cancelled','replaced')),
    price INTEGER NOT NULL CHECK(price >= 0),
    traveller_count INTEGER NOT NULL DEFAULT 1,
    check_in TEXT,
    check_out TEXT,
    date TEXT,
    parent_booking_id TEXT REFERENCES bookings(id),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_bookings_trip ON bookings(trip_id, status);

CREATE TABLE IF NOT EXISTS ledger_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id TEXT NOT NULL REFERENCES trips(id),
    booking_id TEXT NOT NULL REFERENCES bookings(id),
    kind TEXT NOT NULL CHECK(kind IN ('charge','refund','fee')),
    amount INTEGER NOT NULL CHECK(amount > 0),
    note TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ledger_trip ON ledger_entries(trip_id);

CREATE TABLE IF NOT EXISTS travellers (
    id TEXT PRIMARY KEY,
    trip_id TEXT NOT NULL REFERENCES trips(id),
    name TEXT NOT NULL,
    preferences TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_travellers_trip ON travellers(trip_id);

CREATE TABLE IF NOT EXISTS booking_participants (
    booking_id TEXT NOT NULL REFERENCES bookings(id),
    traveller_id TEXT NOT NULL REFERENCES travellers(id),
    share_weight INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (booking_id, traveller_id)
);
"""

# ── Connection Management ────────────────────────────────────────────

_connection: Optional[sqlite3.Connection] = None


def get_connection(db_path: Optional[str] = None) -> sqlite3.Connection:
    """Get or create the singleton database connection."""
    global _connection
    if _connection is None:
        path = db_path or DB_PATH
        _connection = sqlite3.connect(path, check_same_thread=False)
        _connection.row_factory = sqlite3.Row
        # Critical SQLite configuration
        _connection.execute("PRAGMA journal_mode = WAL")
        _connection.execute("PRAGMA foreign_keys = ON")
        _connection.execute("PRAGMA busy_timeout = 5000")
        _connection.execute("PRAGMA synchronous = NORMAL")
        logger.info(f"Database connected: {path}")
    return _connection


def close_connection():
    """Close the database connection."""
    global _connection
    if _connection is not None:
        _connection.close()
        _connection = None


def reset_connection():
    """Reset the connection (for testing)."""
    close_connection()


def init_db(db_path: Optional[str] = None):
    """Create all tables if they don't exist."""
    conn = get_connection(db_path)
    conn.executescript(SCHEMA)
    conn.commit()
    logger.info("Database schema initialized")


# ── Transaction Helper ───────────────────────────────────────────────

@contextmanager
def atomic():
    """Context manager for atomic write transactions using BEGIN IMMEDIATE.

    Usage:
        with atomic() as cursor:
            cursor.execute("INSERT ...")
            cursor.execute("UPDATE ...")
        # Auto-commits on success, rolls back on exception
    """
    conn = get_connection()
    conn.execute("BEGIN IMMEDIATE")
    cursor = conn.cursor()
    try:
        yield cursor
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def query(sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    """Execute a read-only query and return all rows."""
    conn = get_connection()
    return conn.execute(sql, params).fetchall()


def query_one(sql: str, params: tuple = ()) -> Optional[sqlite3.Row]:
    """Execute a read-only query and return one row or None."""
    conn = get_connection()
    return conn.execute(sql, params).fetchone()


def is_seeded() -> bool:
    """Check if the database has been seeded with data."""
    conn = get_connection()
    try:
        row = conn.execute("SELECT COUNT(*) as cnt FROM flights").fetchone()
        return row["cnt"] > 0
    except sqlite3.OperationalError:
        return False
