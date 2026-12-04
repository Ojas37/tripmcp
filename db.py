"""
Database layer — SQLite connection, schema, and transaction helpers.
"""

import os
import sqlite3
import logging
import threading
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

CREATE TABLE IF NOT EXISTS email_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    booking_id TEXT NOT NULL DEFAULT '',
    sent_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('sent','failed','disabled')),
    recipient_hash TEXT NOT NULL,
    recipient_masked TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_email_log_trip ON email_log(trip_id, status);
CREATE INDEX IF NOT EXISTS idx_email_log_recipient ON email_log(recipient_hash, sent_at);
CREATE INDEX IF NOT EXISTS idx_email_log_sent_at ON email_log(sent_at, status);
"""

# ── Connection Management (Thread-Safe) ───────────────────────────────

_local = threading.local()
_conn_lock = threading.Lock()
_write_lock = threading.RLock()
_all_connections: list[sqlite3.Connection] = []
_active_db_path: Optional[str] = None


def get_connection(db_path: Optional[str] = None) -> sqlite3.Connection:
    """Get or create a thread-local database connection."""
    global _active_db_path
    with _conn_lock:
        if db_path is not None:
            _active_db_path = db_path
        target_path = _active_db_path or DB_PATH

    conn = getattr(_local, "conn", None)
    conn_path = getattr(_local, "db_path", None)
    if conn is None or conn_path != target_path:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        if target_path != ":memory:":
            parent = os.path.dirname(os.path.abspath(target_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(target_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA synchronous = NORMAL")
        _local.conn = conn
        _local.db_path = target_path
        with _conn_lock:
            _all_connections.append(conn)
        logger.info(f"Database connected: {target_path}")
    return conn


def close_connection():
    """Close all thread-local database connections."""
    global _active_db_path
    with _conn_lock:
        for conn in _all_connections:
            try:
                conn.close()
            except Exception:
                pass
        _all_connections.clear()
        _active_db_path = None
    _local.conn = None
    _local.db_path = None


def reset_connection():
    """Reset all connections (for testing)."""
    close_connection()


def init_db(db_path: Optional[str] = None):
    """Create all tables if they don't exist."""
    conn = get_connection(db_path)
    with _write_lock:
        conn.executescript(SCHEMA)
        conn.commit()
    logger.info("Database schema initialized")


# ── Transaction Helper ───────────────────────────────────────────────

@contextmanager
def atomic():
    """Context manager for thread-safe atomic write transactions using BEGIN IMMEDIATE."""
    with _write_lock:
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
