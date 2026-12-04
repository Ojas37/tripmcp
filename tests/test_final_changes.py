"""Regression tests for final pre-deployment changes (Items 1, 2, 3)."""

import json
import random
from datetime import timedelta

from config import seed_start_date
from db import query_one, atomic
import server


def _t(fn, **kwargs):
    return fn(**kwargs)


def test_update_trip_traveller_count_up_and_down():
    s0 = seed_start_date()
    d1 = (s0 + timedelta(days=5)).isoformat()
    d2 = (s0 + timedelta(days=7)).isoformat()

    rt = _t(server.create_trip, origin="Mumbai", destination="Goa", start_date=d1, end_date=d2, budget=100000, traveller_count=2)
    tid = rt["data"]["trip_id"]

    fl = _t(server.search_flights, trip_id=tid, origin="Mumbai", destination="Goa", date=d1)["data"]["flights"][0]
    st = _t(server.search_stays, trip_id=tid, city="Goa", check_in=d1, check_out=d2)["data"]["stays"][0]
    ac = _t(server.search_activities, trip_id=tid, city="Goa")["data"]["activities"][0]

    assert _t(server.book_item, trip_id=tid, item_id=fl["id"])["ok"]
    assert _t(server.book_item, trip_id=tid, item_id=st["id"], check_in=d1, check_out=d2)["ok"]
    assert _t(server.book_item, trip_id=tid, item_id=ac["id"], date=d1)["ok"]

    # 2 -> 3: 1 room -> 2 rooms; flights & activities scale 2 -> 3; no change fee
    up = _t(server.update_trip, trip_id=tid, traveller_count=3)
    assert up["ok"], f"2->3 failed: {up}"
    assert up["data"]["traveller_count"] == 3
    assert up["budget"]["balanced"]
    expected_spent = (fl["price_per_person"] * 3) + (st["price_per_night"] * 2 * 2) + (ac["price_per_person"] * 3)
    assert up["budget"]["spent"] == expected_spent

    # 3 -> 2: scales back down cleanly
    down = _t(server.update_trip, trip_id=tid, traveller_count=2)
    assert down["ok"], f"3->2 failed: {down}"
    assert down["data"]["traveller_count"] == 2
    assert down["budget"]["balanced"]
    expected_2 = (fl["price_per_person"] * 2) + (st["price_per_night"] * 2 * 1) + (ac["price_per_person"] * 2)
    assert down["budget"]["spent"] == expected_2


def test_update_trip_traveller_count_sold_out_rollback():
    s0 = seed_start_date()
    d1 = (s0 + timedelta(days=5)).isoformat()
    d2 = (s0 + timedelta(days=7)).isoformat()

    rt = _t(server.create_trip, origin="Mumbai", destination="Goa", start_date=d1, end_date=d2, budget=100000, traveller_count=2)
    tid = rt["data"]["trip_id"]
    fl = _t(server.search_flights, trip_id=tid, origin="Mumbai", destination="Goa", date=d1)["data"]["flights"][0]
    st = _t(server.search_stays, trip_id=tid, city="Goa", check_in=d1, check_out=d2)["data"]["stays"][0]
    assert _t(server.book_item, trip_id=tid, item_id=fl["id"])["ok"]
    assert _t(server.book_item, trip_id=tid, item_id=st["id"], check_in=d1, check_out=d2)["ok"]

    # Force stay rooms_left to 0 so 2->3 (needs +1 room) hits SOLD_OUT AFTER flight succeeds
    with atomic() as cur:
        cur.execute("UPDATE stays SET rooms_left = 0 WHERE id = ?", (st["id"],))
    seats_before = query_one("SELECT seats_left FROM flights WHERE id = ?", (fl["id"],))["seats_left"]
    spent_before = _t(server.get_budget_status, trip_id=tid)["budget"]["spent"]

    fail = _t(server.update_trip, trip_id=tid, traveller_count=3)
    assert not fail["ok"]
    assert fail["error_code"] == "SOLD_OUT"
    assert st["id"] in fail["message"]

    # Full rollback: trip.traveller_count, flight seats, and spent untouched
    sm = _t(server.get_trip_summary, trip_id=tid)
    assert sm["data"]["trip"]["traveller_count"] == 2
    assert query_one("SELECT seats_left FROM flights WHERE id = ?", (fl["id"],))["seats_left"] == seats_before
    assert sm["budget"]["spent"] == spent_before
    assert sm["budget"]["balanced"]


def test_update_trip_traveller_count_over_budget():
    s0 = seed_start_date()
    d1 = (s0 + timedelta(days=5)).isoformat()
    d2 = (s0 + timedelta(days=7)).isoformat()

    rt = _t(server.create_trip, origin="Mumbai", destination="Goa", start_date=d1, end_date=d2, budget=15000, traveller_count=2)
    tid = rt["data"]["trip_id"]
    fl = _t(server.search_flights, trip_id=tid, origin="Mumbai", destination="Goa", date=d1)["data"]["flights"][0]
    assert _t(server.book_item, trip_id=tid, item_id=fl["id"], allow_over_budget=True)["ok"]

    # Tight budget blocks 2 -> 5 unless allow_over_budget=True
    _t(server.update_trip, trip_id=tid, budget=fl["price_per_person"] * 2)
    blocked = _t(server.update_trip, trip_id=tid, traveller_count=5)
    assert not blocked["ok"] and blocked["error_code"] == "OVER_BUDGET"
    assert _t(server.get_trip_summary, trip_id=tid)["data"]["trip"]["traveller_count"] == 2

    allowed = _t(server.update_trip, trip_id=tid, traveller_count=5, allow_over_budget=True)
    assert allowed["ok"] and allowed["data"]["traveller_count"] == 5
    assert allowed["budget"]["over_budget"] and allowed["budget"]["balanced"]


def test_update_trip_traveller_count_randomized_invariants():
    s0 = seed_start_date()
    d1 = (s0 + timedelta(days=10)).isoformat()
    d2 = (s0 + timedelta(days=14)).isoformat()

    rt = _t(server.create_trip, origin="Mumbai", destination="Goa", start_date=d1, end_date=d2, budget=300000, traveller_count=2)
    tid = rt["data"]["trip_id"]
    fl_ids = [x["id"] for x in _t(server.search_flights, trip_id=tid, origin="Mumbai", destination="Goa", date=d1)["data"]["flights"]]
    st_ids = [x["id"] for x in _t(server.search_stays, trip_id=tid, city="Goa", check_in=d1, check_out=d2)["data"]["stays"]]
    ac_ids = [x["id"] for x in _t(server.search_activities, trip_id=tid, city="Goa")["data"]["activities"]]

    rng = random.Random(77)
    active_bks = []
    for _ in range(40):
        op = rng.choice(["book_fl", "book_st", "book_ac", "cancel", "trav", "shift"])
        if op == "book_fl":
            r = _t(server.book_item, trip_id=tid, item_id=rng.choice(fl_ids), allow_over_budget=True)
        elif op == "book_st":
            r = _t(server.book_item, trip_id=tid, item_id=rng.choice(st_ids), check_in=d1, check_out=d2, allow_over_budget=True)
        elif op == "book_ac":
            r = _t(server.book_item, trip_id=tid, item_id=rng.choice(ac_ids), date=d1, allow_over_budget=True)
        elif op == "cancel" and active_bks:
            r = _t(server.cancel_booking, trip_id=tid, booking_id=active_bks.pop(0))
        elif op == "trav":
            r = _t(server.update_trip, trip_id=tid, traveller_count=rng.randint(1, 5), allow_over_budget=True)
        else:
            r = _t(server.shift_trip, trip_id=tid, days=rng.choice([-1, 1]), allow_over_budget=True)
            if r["ok"]:
                d1 = r["data"]["new_start_date"]
                d2 = r["data"]["new_end_date"]

        if r.get("ok") and isinstance(r.get("data"), dict):
            if "id" in r["data"] and str(r["data"]["id"]).startswith("BK-"):
                active_bks.append(r["data"]["id"])
            elif "moved_bookings" in r["data"]:
                active_bks = [m["new_booking_id"] for m in r["data"]["moved_bookings"]]

        bud = _t(server.get_budget_status, trip_id=tid)["budget"]
        assert bud["balanced"], f"Imbalance after {op}: {bud}"
        assert query_one("SELECT MIN(seats_left) AS m FROM flights")["m"] >= 0
        assert query_one("SELECT MIN(rooms_left) AS m FROM stays")["m"] >= 0
        assert query_one("SELECT MIN(spots_left) AS m FROM activities")["m"] >= 0


def test_add_traveller_exceeds_count_warns():
    s0 = seed_start_date()
    d1 = (s0 + timedelta(days=5)).isoformat()
    d2 = (s0 + timedelta(days=7)).isoformat()
    rt = _t(server.create_trip, origin="Mumbai", destination="Goa", start_date=d1, end_date=d2, budget=50000, traveller_count=1)
    tid = rt["data"]["trip_id"]
    r1 = _t(server.add_traveller, trip_id=tid, name="Alice")
    assert r1["ok"] and r1["warnings"] == []
    r2 = _t(server.add_traveller, trip_id=tid, name="Bob")
    assert r2["ok"] and any("update_trip" in w for w in r2["warnings"])


def test_off_route_stays_and_activities_warn():
    s0 = seed_start_date()
    d1 = (s0 + timedelta(days=5)).isoformat()
    d2 = (s0 + timedelta(days=7)).isoformat()
    rt = _t(server.create_trip, origin="Mumbai", destination="Goa", start_date=d1, end_date=d2, budget=50000)
    tid = rt["data"]["trip_id"]

    st = _t(server.search_stays, trip_id=tid, city="Jaipur", check_in=d1, check_out=d2)
    assert st["ok"] and st["data"]["count"] > 0
    assert any("does not match" in w.lower() for w in st["warnings"])

    ac = _t(server.search_activities, trip_id=tid, city="Jaipur")
    assert ac["ok"] and ac["data"]["count"] > 0
    assert any("does not match" in w.lower() for w in ac["warnings"])


def test_get_trip_summary_compact():
    s0 = seed_start_date()
    d1 = (s0 + timedelta(days=5)).isoformat()
    d2 = (s0 + timedelta(days=7)).isoformat()
    rt = _t(server.create_trip, origin="Mumbai", destination="Goa", start_date=d1, end_date=d2, budget=100000, traveller_count=2)
    tid = rt["data"]["trip_id"]

    fl = _t(server.search_flights, trip_id=tid, origin="Mumbai", destination="Goa", date=d1)["data"]["flights"][0]
    st = _t(server.search_stays, trip_id=tid, city="Goa", check_in=d1, check_out=d2)["data"]["stays"][0]
    bk1 = _t(server.book_item, trip_id=tid, item_id=fl["id"])["data"]["id"]
    _t(server.cancel_booking, trip_id=tid, booking_id=bk1)
    assert _t(server.book_item, trip_id=tid, item_id=fl["id"])["ok"]
    assert _t(server.book_item, trip_id=tid, item_id=st["id"], check_in=d1, check_out=d2)["ok"]

    sm = _t(server.get_trip_summary, trip_id=tid)
    assert sm["ok"] and sm["budget"]["balanced"]
    raw_bytes = len(json.dumps(sm).encode("utf-8"))
    assert raw_bytes < 6144, f"Summary too large: {raw_bytes} bytes"

    inactive = sm["data"]["cancelled_or_replaced_bookings"]
    assert len(inactive) == 1
    assert set(inactive[0].keys()) == {"id", "type", "name", "price", "refund", "fee"}

    ls = sm["data"]["ledger_summary"]
    assert len(ls["entries"]) <= 15
    assert ls["total_entries"] >= 3
    assert {"charges", "refunds", "fees"}.issubset(ls["totals"].keys())
    assert "note" in ls
