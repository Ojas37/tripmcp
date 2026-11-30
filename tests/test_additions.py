"""
Regression tests for Additions:
1. shift_trip(trip_id, days) — atomic shift + rollback on failure
2. reset_demo_data() — full seed restore
3. set_traveller_preferences & group_fit in search results
"""
from datetime import timedelta
import pytest

import server
from db import atomic, query
from helpers import seed_start_date
from services.trip import create_trip, get_trip
from services.booking import book_item, BookingError, get_all_bookings
from services.ledger import get_budget
from services.itinerary import build_itinerary
from services.search import search_flights, search_stays, search_activities
from services.split import add_traveller


def test_addition_1_shift_trip_atomic_and_rollback():
    from services.booking import shift_trip

    start = seed_start_date()
    end = start + timedelta(days=4)
    tid = create_trip("Mumbai", "Goa", start.isoformat(), end.isoformat(), 100000, 2)["trip_id"]

    fl = query("SELECT id, date FROM flights WHERE origin='BOM' AND destination='GOI' AND date=? LIMIT 1", (start.isoformat(),))[0]
    st = query("SELECT id FROM stays WHERE city='GOI' AND rooms_left >= 2 LIMIT 1")[0]
    ac = query("SELECT id FROM activities WHERE city='GOI' AND spots_left >= 4 LIMIT 1")[0]

    book_item(tid, fl["id"], date=fl["date"])
    book_item(tid, st["id"], check_in=start.isoformat(), check_out=end.isoformat())
    book_item(tid, ac["id"], date=(start + timedelta(days=1)).isoformat())

    # 1. Shift +2 days -> all active bookings + trip dates move, balanced=True, no conflicts
    res = shift_trip(tid, 2)
    t_after = get_trip(tid)
    assert t_after["start_date"] == (start + timedelta(days=2)).isoformat()
    assert t_after["end_date"] == (end + timedelta(days=2)).isoformat()

    b = get_budget(tid)
    assert b.balanced is True
    assert res["change_fee"] == 1000  # ₹500 * 2 travellers for 1 flight

    _, warnings = build_itinerary(tid)
    assert not any("outside" in w.lower() for w in warnings)

    # 2. Shift beyond 120-day seed window -> must fail AND roll back trip dates & bookings!
    with pytest.raises(BookingError):
        shift_trip(tid, 200)
    t_rolled = get_trip(tid)
    assert t_rolled["start_date"] == (start + timedelta(days=2)).isoformat()
    assert get_budget(tid).balanced is True


def test_addition_2_reset_demo_data():
    from services.trip import reset_demo_data

    start = seed_start_date()
    end = start + timedelta(days=3)
    tid = create_trip("Mumbai", "Goa", start.isoformat(), end.isoformat(), 60000, 2)["trip_id"]
    fl = query("SELECT id, date, seats_left FROM flights WHERE origin='BOM' AND destination='GOI' AND date=? LIMIT 1", (start.isoformat(),))[0]
    book_item(tid, fl["id"], date=fl["date"])
    assert query("SELECT seats_left FROM flights WHERE id=?", (fl["id"],))[0]["seats_left"] == fl["seats_left"] - 2

    reset_demo_data()
    assert query("SELECT COUNT(*) as c FROM trips")[0]["c"] == 0
    assert query("SELECT seats_left FROM flights WHERE id=?", (fl["id"],))[0]["seats_left"] == fl["seats_left"]


def test_addition_3_set_traveller_preferences_and_group_fit():
    from services.split import set_traveller_preferences

    start = seed_start_date()
    end = start + timedelta(days=3)
    tid = create_trip("Mumbai", "Goa", start.isoformat(), end.isoformat(), 60000, 2)["trip_id"]
    tv1 = add_traveller(tid, "Ravi", likes=["beaches"])["traveller_id"]
    tv2 = add_traveller(tid, "Asha")["traveller_id"]
    set_traveller_preferences(tid, tv2, likes=["beaches"], dislikes=["early_flights"])

    flights = search_flights(tid, "Mumbai", "Goa", start.isoformat(), max_results=10)
    assert all("group_fit" in f for f in flights)
    early_fls = [f for f in flights if f["departure_time"] < "08:00"]
    if early_fls:
        assert "Asha" in early_fls[0]["group_fit"]
