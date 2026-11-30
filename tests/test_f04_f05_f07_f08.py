"""
Regression tests for F-04, F-05, F-07, F-08.
"""
from datetime import timedelta
import pytest

from db import query
from helpers import seed_start_date
from services.trip import create_trip, update_trip
from services.booking import book_item, change_booking, BookingError
from services.itinerary import build_itinerary


def _setup_trip():
    start = seed_start_date()
    end = start + timedelta(days=4)
    tid = create_trip("Mumbai", "Goa", start.isoformat(), end.isoformat(), 100000, 2)["trip_id"]
    return tid, start, end


def test_f04_reject_cross_city_stay_unrelated_flight_and_out_of_range():
    tid, start, end = _setup_trip()

    # 1. Stay in Delhi for a Mumbai->Goa trip
    del_stay = query("SELECT id FROM stays WHERE city='DEL' LIMIT 1")[0]["id"]
    with pytest.raises(BookingError) as e1:
        book_item(tid, del_stay, check_in=start.isoformat(), check_out=end.isoformat())
    assert e1.value.error_code == "VALIDATION_ERROR"
    assert getattr(e1.value, "next_hint", "")

    # 2. Unrelated flight route DEL->BLR
    del_blr = query("SELECT id, date FROM flights WHERE origin='DEL' AND destination='BLR' AND date=? LIMIT 1", (start.isoformat(),))[0]
    with pytest.raises(BookingError) as e2:
        book_item(tid, del_blr["id"], date=del_blr["date"])
    assert e2.value.error_code == "VALIDATION_ERROR"

    # 3. Flight date outside trip dates
    fl_out = query("SELECT id, date FROM flights WHERE origin='BOM' AND destination='GOI' AND date=? LIMIT 1", ((start + timedelta(days=10)).isoformat(),))[0]
    with pytest.raises(BookingError) as e3:
        book_item(tid, fl_out["id"], date=fl_out["date"])
    assert e3.value.error_code == "VALIDATION_ERROR"

    # 4. Return flight GOI->BOM within trip dates MUST be allowed
    ret_fl = query("SELECT id, date FROM flights WHERE origin='GOI' AND destination='BOM' AND date=? LIMIT 1", (end.isoformat(),))[0]
    bk_ret = book_item(tid, ret_fl["id"], date=ret_fl["date"])
    assert bk_ret["id"].startswith("BK-")

    # 5. Activity outside booked stay dates must be rejected
    goi_stay = query("SELECT id FROM stays WHERE city='GOI' LIMIT 1")[0]["id"]
    book_item(tid, goi_stay, check_in=start.isoformat(), check_out=(start + timedelta(days=2)).isoformat())
    goi_act = query("SELECT id FROM activities WHERE city='GOI' LIMIT 1")[0]["id"]
    with pytest.raises(BookingError) as e5:
        book_item(tid, goi_act, date=(start + timedelta(days=3)).isoformat())
    assert e5.value.error_code == "VALIDATION_ERROR"


def test_f05_change_flight_new_date_resolves_flight():
    tid, start, end = _setup_trip()
    fl = query("SELECT * FROM flights WHERE origin='BOM' AND destination='GOI' AND date=? ORDER BY departure_time LIMIT 1 OFFSET 1", (start.isoformat(),))[0]
    bk = book_item(tid, fl["id"], date=fl["date"])

    new_date = (start + timedelta(days=1)).isoformat()
    res = change_booking(tid, bk["id"], new_date=new_date)
    new_bk = query("SELECT * FROM bookings WHERE id=?", (res["new_booking_id"],))[0]
    new_fl = query("SELECT * FROM flights WHERE id=?", (new_bk["item_id"],))[0]
    assert new_fl["date"] == new_date, f"Expected flight on {new_date}, got {new_fl['id']} ({new_fl['date']})"
    assert new_bk["date"] == new_date


def test_f07_itinerary_warns_on_out_of_trip_date_bookings():
    tid, start, end = _setup_trip()
    fl = query("SELECT id, date FROM flights WHERE origin='BOM' AND destination='GOI' AND date=? LIMIT 1", (end.isoformat(),))[0]
    book_item(tid, fl["id"], date=fl["date"])
    # Shorten trip so flight on old end_date is now outside trip dates
    update_trip(tid, end_date=(start + timedelta(days=2)).isoformat())
    _, warnings = build_itinerary(tid)
    assert any("outside" in w.lower() for w in warnings), f"Expected out-of-trip-date warning, got {warnings}"


def test_f08_same_activity_on_two_different_dates_allowed():
    tid, start, end = _setup_trip()
    act = query("SELECT id FROM activities WHERE city='GOI' LIMIT 1")[0]["id"]
    b1 = book_item(tid, act, date=start.isoformat())
    b2 = book_item(tid, act, date=(start + timedelta(days=1)).isoformat())
    assert b1["id"] != b2["id"]
    # Same activity on SAME date still blocked
    with pytest.raises(BookingError) as exc:
        book_item(tid, act, date=start.isoformat())
    assert exc.value.error_code == "ALREADY_ACTIVE"
