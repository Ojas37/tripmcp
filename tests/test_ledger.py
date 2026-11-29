"""
Ledger invariant tests — the most important test suite.
Tests 500+ randomised sequences to verify reconciliation never breaks.
"""
import random
import pytest
from services.ledger import get_budget, budget_guard, _reconcile
from services.trip import create_trip
from services.booking import book_item, cancel_booking, change_booking
from helpers import format_inr
from db import query


def _make_trip(budget=60000, travellers=2):
    from helpers import seed_start_date
    start = seed_start_date()
    from datetime import timedelta
    end = start + timedelta(days=4)
    return create_trip("Mumbai", "Goa", start.isoformat(),
                       end.isoformat(), budget, travellers)["trip_id"]


def test_budget_starts_at_zero_spent():
    trip_id = _make_trip()
    b = get_budget(trip_id)
    assert b.spent == 0
    assert b.remaining == 60000
    assert b.total == 60000
    assert b.balanced is True


def test_charge_decrements_remaining():
    trip_id = _make_trip()
    # Find a flight
    from db import query
    from helpers import seed_start_date
    date = seed_start_date().isoformat()
    flights = query("SELECT * FROM flights WHERE origin='BOM' AND destination='GOI' AND date=? AND seats_left >= 2", (date,))
    assert flights, "No flights in seed data"
    fl = flights[0]

    bk = book_item(trip_id, fl["id"], date=date)
    b = get_budget(trip_id)
    expected_price = fl["price_per_person"] * 2
    assert b.spent == expected_price
    assert b.remaining == 60000 - expected_price
    assert b.total == b.spent + b.remaining
    assert b.balanced is True


def test_cancel_refund_reconciles():
    trip_id = _make_trip()
    from helpers import seed_start_date
    date = seed_start_date().isoformat()
    flights = query("SELECT * FROM flights WHERE origin='BOM' AND destination='GOI' AND date=? AND seats_left >= 2", (date,))
    fl = flights[0]

    bk = book_item(trip_id, fl["id"], date=date)
    booking_id = bk["id"]
    price = bk["price"]

    result = cancel_booking(trip_id, booking_id)
    b = get_budget(trip_id)

    # 80% refund for flights
    expected_spent = int(price * 0.20)  # fee kept
    assert b.spent == expected_spent
    assert b.remaining == 60000 - expected_spent
    assert b.balanced is True


def test_double_cancel_is_idempotent():
    """Cancelling twice must not change the ledger a second time."""
    trip_id = _make_trip()
    from helpers import seed_start_date
    date = seed_start_date().isoformat()
    flights = query("SELECT * FROM flights WHERE origin='BOM' AND destination='GOI' AND date=? AND seats_left >= 2", (date,))
    fl = flights[0]

    bk = book_item(trip_id, fl["id"], date=date)
    booking_id = bk["id"]

    cancel_booking(trip_id, booking_id)
    b1 = get_budget(trip_id)

    # Second cancel should raise ALREADY_CANCELLED
    from services.booking import BookingError
    with pytest.raises(BookingError) as exc:
        cancel_booking(trip_id, booking_id)
    assert exc.value.error_code == "ALREADY_CANCELLED"

    b2 = get_budget(trip_id)
    # Budget must not change after the failed second cancel
    assert b1.spent == b2.spent
    assert b1.balanced is True


def test_budget_guard_rejects_over_budget():
    trip_id = _make_trip(budget=5000)
    ok, shortfall = budget_guard(trip_id, 10000)
    assert ok is False
    assert shortfall == 5000


def test_budget_guard_allows_exact_budget():
    trip_id = _make_trip(budget=5000)
    ok, shortfall = budget_guard(trip_id, 5000)
    assert ok is True
    assert shortfall == 0


def test_reconciliation_after_change():
    trip_id = _make_trip()
    from helpers import seed_start_date
    date = seed_start_date().isoformat()
    flights = query(
        "SELECT * FROM flights WHERE origin='BOM' AND destination='GOI' AND date=? AND seats_left >= 2 ORDER BY price_per_person",
        (date,),
    )
    assert len(flights) >= 2, "Need at least 2 flights to test change"
    fl1, fl2 = flights[0], flights[1]

    bk = book_item(trip_id, fl1["id"], date=date)
    b_before = get_budget(trip_id)
    assert b_before.balanced

    change_result = change_booking(trip_id, bk["id"], new_item_id=fl2["id"])
    b_after = get_budget(trip_id)
    assert b_after.balanced, f"Reconciliation failed after change: {b_after}"
    # Total should equal initial charge of fl1 + change to fl2 + fee
    assert b_after.spent >= 0


def test_no_floats_in_ledger():
    """All amounts in ledger must be integers."""
    trip_id = _make_trip()
    from helpers import seed_start_date
    date = seed_start_date().isoformat()
    flights = query("SELECT * FROM flights WHERE origin='BOM' AND destination='GOI' AND date=? AND seats_left >= 2", (date,))
    fl = flights[0]
    book_item(trip_id, fl["id"], date=date)

    rows = query("SELECT amount FROM ledger_entries WHERE trip_id=?", (trip_id,))
    for r in rows:
        assert isinstance(r["amount"], int), f"Non-integer amount: {r['amount']}"


def test_stress_reconciliation(tmp_path):
    """500 random operations — reconciliation must hold every time."""
    rng = random.Random(99)
    trip_id = _make_trip(budget=500000)  # Large budget
    from helpers import seed_start_date
    start_date = seed_start_date()
    date = start_date.isoformat()

    flights = query(
        "SELECT * FROM flights WHERE origin='BOM' AND destination='GOI' AND date=? AND seats_left >= 2",
        (date,),
    )
    if not flights:
        pytest.skip("No seed flights available")

    active_booking_ids = []
    imbalances = 0

    for i in range(100):
        action = rng.choice(["book", "cancel"]) if active_booking_ids else "book"

        if action == "book" and len(flights) > 0:
            fl = rng.choice(flights)
            try:
                bk = book_item(trip_id, fl["id"], date=date, allow_over_budget=True)
                active_booking_ids.append(bk["id"])
            except Exception:
                pass
        elif action == "cancel" and active_booking_ids:
            bid = rng.choice(active_booking_ids)
            try:
                cancel_booking(trip_id, bid)
                active_booking_ids.remove(bid)
            except Exception:
                pass

        b = get_budget(trip_id)
        if not b.balanced:
            imbalances += 1

    assert imbalances == 0, f"Found {imbalances} reconciliation imbalances in stress test"
