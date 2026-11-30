"""
Regression tests for F-02, F-03, F-09, F-06, F-11, F-12, F-13.
"""
import asyncio
import json
from datetime import timedelta
import pytest
from fastmcp import Client

import config
import server
from db import query
from helpers import seed_start_date, resolve_city
from services.trip import create_trip, update_trip, TripError
from services.booking import book_item, cancel_booking
from services.split import add_traveller, split_costs
from services.ledger import get_budget


def test_f02_add_traveller_across_multiple_trips():
    start = seed_start_date()
    end = start + timedelta(days=3)
    t1 = create_trip("Mumbai", "Goa", start.isoformat(), end.isoformat(), 50000, 2)["trip_id"]
    t2 = create_trip("Delhi", "Jaipur", start.isoformat(), end.isoformat(), 50000, 2)["trip_id"]

    r1 = add_traveller(t1, "Ravi")
    r2 = add_traveller(t2, "Asha")
    assert r1["traveller_id"] != r2["traveller_id"]


def test_f03_split_costs_includes_cancellation_fees():
    start = seed_start_date()
    end = start + timedelta(days=3)
    tid = create_trip("Mumbai", "Goa", start.isoformat(), end.isoformat(), 60000, 2)["trip_id"]
    add_traveller(tid, "Ravi")
    add_traveller(tid, "Asha")

    fl = query("SELECT id, date FROM flights WHERE origin='BOM' AND destination='GOI' AND date=? LIMIT 1", (start.isoformat(),))[0]
    bk = book_item(tid, fl["id"], date=fl["date"])
    cancel_booking(tid, bk["id"])

    b = get_budget(tid)
    sp = split_costs(tid)
    assert b.spent > 0
    assert sp["total_spent"] == b.spent
    assert sum(p["share"] for p in sp["split"]) == b.spent


def test_f09_add_traveller_docstring_no_dead_tool_ref():
    doc = server.add_traveller.fn.__doc__ if hasattr(server.add_traveller, "fn") else server.add_traveller.__doc__
    assert "get_balances" not in (doc or "")


def test_f06_loose_types_return_envelope():
    start = seed_start_date()
    end = start + timedelta(days=3)

    async def run():
        async with Client(server.mcp) as c:
            # Float budget -> should return ResponseEnvelope error (not raw Pydantic error)
            r1 = await c.call_tool("create_trip", {
                "origin": "Mumbai", "destination": "Goa",
                "start_date": start.isoformat(), "end_date": end.isoformat(),
                "budget": 60000.5,
            }, raise_on_error=False)
            d1 = json.loads(r1.content[0].text)
            assert d1["ok"] is False
            assert d1["error_code"] == "VALIDATION_ERROR"

            # String integer budget & traveller_count -> should coerce or return envelope
            r2 = await c.call_tool("create_trip", {
                "origin": "Mumbai", "destination": "Goa",
                "start_date": start.isoformat(), "end_date": end.isoformat(),
                "budget": "60000", "traveller_count": "2",
            }, raise_on_error=False)
            d2 = json.loads(r2.content[0].text)
            assert d2["ok"] is True
            tid = d2["data"]["trip_id"]

            # max_results=999 -> should return ResponseEnvelope (clamped or validation error), not raw Pydantic
            r3 = await c.call_tool("search_flights", {
                "trip_id": tid, "origin": "Mumbai", "destination": "Goa",
                "date": start.isoformat(), "max_results": 999,
            }, raise_on_error=False)
            d3 = json.loads(r3.content[0].text)
            assert d3["ok"] is True

    asyncio.run(run())


def test_f11_hardening_caps_pins_docker_ist():
    start = seed_start_date()
    end = start + timedelta(days=3)
    with pytest.raises(TripError) as exc:
        create_trip("A" * 201, "Goa", start.isoformat(), end.isoformat(), 50000, 1)
    assert exc.value.error_code == "VALIDATION_ERROR"

    with open("requirements.txt") as f:
        reqs = f.read()
    assert "fastmcp==4.1.8" in reqs
    assert "mcp==2.3.0" in reqs

    with open("Dockerfile") as f:
        df = f.read()
    assert "USER " in df


def test_f12_city_aliases():
    assert resolve_city("Bombay") == "BOM"
    assert resolve_city("Bangalore") == "BLR"
    assert resolve_city("Panaji") == "GOI"
    assert resolve_city("Cochin") == "COK"


def test_f13_update_trip_warns_when_bookings_outside_new_dates():
    start = seed_start_date()
    end = start + timedelta(days=4)
    tid = create_trip("Mumbai", "Goa", start.isoformat(), end.isoformat(), 60000, 2)["trip_id"]
    fl = query("SELECT id, date FROM flights WHERE origin='BOM' AND destination='GOI' AND date=? LIMIT 1", (end.isoformat(),))[0]
    book_item(tid, fl["id"], date=fl["date"])

    _, warnings = update_trip(tid, end_date=(start + timedelta(days=2)).isoformat())
    assert any("outside" in w.lower() for w in warnings)
