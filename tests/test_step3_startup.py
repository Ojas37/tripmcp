"""
Regression tests for STEP 3: DB directory creation, idempotent seed,
auto-extending flight window (<45 days left), and AUTO_RESET_ON_BOOT.
"""
import os
from datetime import timedelta

import config
import server
from db import atomic, init_db, query, reset_connection
from helpers import seed_start_date, seed_end_date
from seed import extend_flight_window_if_needed, seed_database
from services.trip import create_trip
from services.booking import book_item


def test_db_creates_missing_parent_directory(tmp_path):
    nested_db = str(tmp_path / "nested" / "dir" / "trip.db")
    reset_connection()
    init_db(nested_db)
    assert os.path.exists(nested_db)
    reset_connection()


def test_seed_is_idempotent_and_extend_window_preserves_state():
    # Calling seed_database() again must not duplicate or fail
    seed_database()

    start = seed_start_date()
    end = start + timedelta(days=3)
    tid = create_trip("Mumbai", "Goa", start.isoformat(), end.isoformat(), 60000, 2)["trip_id"]
    fl = query("SELECT id, date, seats_left FROM flights WHERE origin='BOM' AND destination='GOI' AND date=? LIMIT 1", (start.isoformat(),))[0]
    book_item(tid, fl["id"], date=fl["date"])
    seats_after_book = query("SELECT seats_left FROM flights WHERE id=?", (fl["id"],))[0]["seats_left"]
    assert seats_after_book == fl["seats_left"] - 2

    # Simulate stale window: delete flights beyond today + 20 days
    cutoff = (start + timedelta(days=20)).isoformat()
    with atomic() as cur:
        cur.execute("DELETE FROM flights WHERE date > ?", (cutoff,))

    added = extend_flight_window_if_needed(min_days_ahead=45)
    assert added > 0

    max_date = query("SELECT MAX(date) as m FROM flights")[0]["m"]
    assert max_date == seed_end_date().isoformat()
    # Existing trip, booking, and seats_left must be untouched
    assert query("SELECT COUNT(*) as c FROM trips WHERE id=?", (tid,))[0]["c"] == 1
    assert query("SELECT seats_left FROM flights WHERE id=?", (fl["id"],))[0]["seats_left"] == seats_after_book


def test_auto_reset_on_boot(monkeypatch):
    start = seed_start_date()
    end = start + timedelta(days=3)
    create_trip("Mumbai", "Goa", start.isoformat(), end.isoformat(), 60000, 2)
    assert query("SELECT COUNT(*) as c FROM trips")[0]["c"] >= 1

    monkeypatch.setenv("AUTO_RESET_ON_BOOT", "false")
    server.startup()
    assert query("SELECT COUNT(*) as c FROM trips")[0]["c"] >= 1

    monkeypatch.setenv("AUTO_RESET_ON_BOOT", "true")
    server.startup()
    assert query("SELECT COUNT(*) as c FROM trips")[0]["c"] == 0
