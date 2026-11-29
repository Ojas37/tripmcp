"""
Booking lifecycle tests — book, change, cancel, inventory.
"""
import pytest
from db import query
from helpers import seed_start_date
from services.booking import book_item, cancel_booking, change_booking, BookingError
from services.trip import create_trip
from services.ledger import get_budget


def _make_trip(budget=60000, travellers=2):
    from datetime import timedelta
    start = seed_start_date()
    end = start + timedelta(days=4)
    return create_trip("Mumbai", "Goa", start.isoformat(), end.isoformat(),
                       budget, travellers)["trip_id"]


def _get_flight(seats_needed=2):
    date = seed_start_date().isoformat()
    rows = query(
        "SELECT * FROM flights WHERE origin='BOM' AND destination='GOI' AND date=? AND seats_left >= ? ORDER BY price_per_person",
        (date, seats_needed),
    )
    return rows[0] if rows else None


def _get_stay():
    rows = query("SELECT * FROM stays WHERE city='GOI' AND rooms_left >= 1")
    return rows[0] if rows else None


def _get_activity():
    rows = query("SELECT * FROM activities WHERE city='GOI' AND spots_left >= 2")
    return rows[0] if rows else None


def test_book_flight_decrements_seats():
    trip_id = _make_trip()
    fl = _get_flight()
    seats_before = fl["seats_left"]

    bk = book_item(trip_id, fl["id"], date=seed_start_date().isoformat())
    fl_after = query("SELECT seats_left FROM flights WHERE id=?", (fl["id"],))[0]
    assert fl_after["seats_left"] == seats_before - 2


def test_cancel_flight_restores_seats():
    trip_id = _make_trip()
    fl = _get_flight()
    date = seed_start_date().isoformat()
    seats_before = fl["seats_left"]

    bk = book_item(trip_id, fl["id"], date=date)
    cancel_booking(trip_id, bk["id"])

    fl_after = query("SELECT seats_left FROM flights WHERE id=?", (fl["id"],))[0]
    assert fl_after["seats_left"] == seats_before


def test_book_stay_decrements_rooms():
    trip_id = _make_trip()
    stay = _get_stay()
    rooms_before = stay["rooms_left"]
    from datetime import timedelta
    start = seed_start_date()
    ci = start.isoformat()
    co = (start + timedelta(days=3)).isoformat()

    bk = book_item(trip_id, stay["id"], check_in=ci, check_out=co)
    stay_after = query("SELECT rooms_left FROM stays WHERE id=?", (stay["id"],))[0]
    # 2 travellers = 1 room needed
    assert stay_after["rooms_left"] == rooms_before - 1


def test_book_activity_decrements_spots():
    trip_id = _make_trip()
    act = _get_activity()
    spots_before = act["spots_left"]
    date = seed_start_date().isoformat()

    bk = book_item(trip_id, act["id"], date=date)
    act_after = query("SELECT spots_left FROM activities WHERE id=?", (act["id"],))[0]
    assert act_after["spots_left"] == spots_before - 2


def test_sold_out_raises_error():
    """Booking with no seats left raises SOLD_OUT."""
    trip_id = _make_trip(travellers=1)
    # Set a flight to 0 seats
    fl = _get_flight(seats_needed=1)
    from db import atomic
    with atomic() as cur:
        cur.execute("UPDATE flights SET seats_left=0 WHERE id=?", (fl["id"],))

    with pytest.raises(BookingError) as exc:
        book_item(trip_id, fl["id"], date=seed_start_date().isoformat())
    assert exc.value.error_code == "SOLD_OUT"


def test_over_budget_raises_error():
    trip_id = _make_trip(budget=100)  # Tiny budget
    fl = _get_flight()

    with pytest.raises(BookingError) as exc:
        book_item(trip_id, fl["id"], date=seed_start_date().isoformat())
    assert exc.value.error_code == "OVER_BUDGET"


def test_allow_over_budget_succeeds():
    trip_id = _make_trip(budget=100)
    fl = _get_flight()

    bk = book_item(trip_id, fl["id"], date=seed_start_date().isoformat(), allow_over_budget=True)
    assert bk["id"] is not None
    b = get_budget(trip_id)
    assert b.over_budget is True


def test_already_active_error():
    """Booking same item twice raises ALREADY_ACTIVE."""
    trip_id = _make_trip()
    fl = _get_flight()
    date = seed_start_date().isoformat()

    book_item(trip_id, fl["id"], date=date)
    with pytest.raises(BookingError) as exc:
        book_item(trip_id, fl["id"], date=date)
    assert exc.value.error_code == "ALREADY_ACTIVE"


def test_change_is_atomic_rollback():
    """Change to a non-existent item must not modify anything."""
    trip_id = _make_trip()
    fl = _get_flight()
    date = seed_start_date().isoformat()

    bk = book_item(trip_id, fl["id"], date=date)
    b_before = get_budget(trip_id)

    with pytest.raises(BookingError) as exc:
        change_booking(trip_id, bk["id"], new_item_id="FL-FAKE-ITEM")
    assert exc.value.error_code == "NOT_FOUND"

    b_after = get_budget(trip_id)
    assert b_before.spent == b_after.spent
    assert b_after.balanced is True


def test_flight_refund_policy():
    """Flight cancellation refunds exactly 80%."""
    trip_id = _make_trip()
    fl = _get_flight()
    date = seed_start_date().isoformat()

    bk = book_item(trip_id, fl["id"], date=date)
    price = bk["price"]

    result = cancel_booking(trip_id, bk["id"])
    expected_refund = int(price * 0.80)
    assert result["refund_amount"] == expected_refund
    assert result["fee_kept"] == price - expected_refund


def test_activity_full_refund():
    """Activity cancellation refunds 100%."""
    trip_id = _make_trip()
    act = _get_activity()
    date = seed_start_date().isoformat()

    bk = book_item(trip_id, act["id"], date=date)
    price = bk["price"]

    result = cancel_booking(trip_id, bk["id"])
    assert result["refund_amount"] == price
    assert result["fee_kept"] == 0
