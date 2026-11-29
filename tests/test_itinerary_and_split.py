"""
Tests for itinerary builder, conflict detection, and P1 split_costs.
"""
from datetime import timedelta

from db import query
from helpers import seed_start_date
from services.trip import create_trip, reset_trip
from services.booking import book_item
from services.itinerary import build_itinerary
from services.split import add_traveller, split_costs


def test_itinerary_builds_and_detects_missing_return_flight():
    start = seed_start_date()
    end = start + timedelta(days=3)
    trip_id = create_trip("Mumbai", "Goa", start.isoformat(), end.isoformat(), 60000, 2)["trip_id"]

    fl = query(
        "SELECT * FROM flights WHERE origin='BOM' AND destination='GOI' AND date=? AND seats_left >= 2",
        (start.isoformat(),),
    )[0]
    book_item(trip_id, fl["id"], date=start.isoformat())

    days, warnings = build_itinerary(trip_id)
    assert len(days) == 4  # start..end inclusive
    assert any("return flight" in w.lower() for w in warnings)


def test_itinerary_detects_same_slot_activity_conflict():
    start = seed_start_date()
    end = start + timedelta(days=3)
    trip_id = create_trip("Mumbai", "Goa", start.isoformat(), end.isoformat(), 60000, 2)["trip_id"]

    stay = query("SELECT * FROM stays WHERE city='GOI' AND rooms_left >= 1")[0]
    book_item(trip_id, stay["id"], check_in=start.isoformat(), check_out=end.isoformat())

    morning_acts = query(
        "SELECT * FROM activities WHERE city='GOI' AND slot='morning' AND spots_left >= 2"
    )
    assert len(morning_acts) >= 2
    act_date = (start + timedelta(days=1)).isoformat()
    book_item(trip_id, morning_acts[0]["id"], date=act_date)
    book_item(trip_id, morning_acts[1]["id"], date=act_date)

    _, warnings = build_itinerary(trip_id)
    assert any("morning" in w.lower() for w in warnings)


def test_split_costs_equal_with_remainder():
    start = seed_start_date()
    end = start + timedelta(days=3)
    trip_id = create_trip("Mumbai", "Goa", start.isoformat(), end.isoformat(), 60000, 3)["trip_id"]

    add_traveller(trip_id, "Ravi", likes=["beaches"])
    add_traveller(trip_id, "Asha", dislikes=["early_flights"])
    add_traveller(trip_id, "Priya")

    stay = query("SELECT * FROM stays WHERE city='GOI' AND rooms_left >= 2")[0]
    book_item(trip_id, stay["id"], check_in=start.isoformat(), check_out=end.isoformat())

    result = split_costs(trip_id, method="equal")
    assert result["traveller_count"] == 3
    total_split = sum(p["share"] for p in result["split"])
    assert total_split == result["total_spent"]
    assert len(result["transfers"]) == 2
