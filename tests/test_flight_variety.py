"""Regression tests for stratified flight variety and one-time v2 flight migration."""
import random
from datetime import timedelta

import config
from db import atomic, query, query_one
from helpers import seed_start_date
from seed import migrate_catalog_if_needed
from services.booking import book_item, cancel_booking
from services.ledger import get_budget
from services.search import search_flights
from services.trip import create_trip


def test_stratified_flight_variety_across_10_routes_and_5_dates():
    rng = random.Random(123)
    codes = list(config.CITY_CATALOG.keys())
    all_pairs = [(o, d) for o in codes for d in codes if o != d]
    routes = rng.sample(all_pairs, 10)
    start = seed_start_date()
    dates = [(start + timedelta(days=offset)).isoformat() for offset in rng.sample(range(0, 85), 5)]

    for orig, dest in routes:
        for d_str in dates:
            rows = query(
                "SELECT * FROM flights WHERE origin=? AND destination=? AND date=? ORDER BY price_per_person",
                (orig, dest, d_str),
            )
            assert len(rows) == 3, f"{orig}->{dest} on {d_str} has {len(rows)} flights"
            prices = [r["price_per_person"] for r in rows]
            assert len(set(prices)) == 3, f"Duplicate prices on {orig}->{dest} {d_str}: {prices}"

            has_cheap_or_early = any(
                r["departure_time"] < "08:00" or "cheapest" in r["tags"] or "red_eye" in r["tags"] or "early_morning" in r["tags"]
                for r in rows
            )
            has_midday = any("09:00" <= r["departure_time"] <= "15:00" for r in rows)
            has_premium = any("afternoon" in r["tags"] or "evening" in r["tags"] or r["price_per_person"] == max(prices) for r in rows)
            assert has_cheap_or_early, f"Missing cheap/early on {orig}->{dest} {d_str}"
            assert has_midday, f"Missing 09:00-15:00 mid-day on {orig}->{dest} {d_str}"
            assert has_premium, f"Missing premium on {orig}->{dest} {d_str}"

    # Verify dislikes=["early_flights"] ranks mid-day flight first with price diff reason
    orig, dest = routes[0]
    d_str = dates[0]
    # Ensure enough seats on all 3 flights for 2 travellers
    with atomic() as cur:
        cur.execute("UPDATE flights SET seats_left = 20 WHERE origin=? AND destination=? AND date=?", (orig, dest, d_str))
    tid = create_trip(orig, dest, d_str, (start + timedelta(days=88)).isoformat(), 120000, 2, dislikes=["early_flights"])["trip_id"]
    res = search_flights(tid, orig, dest, d_str, sort_by="score", max_results=5)
    assert len(res) == 3
    top = res[0]
    assert "09:00" <= top["departure_time"] <= "15:00", f"Expected mid-day first, got {top['departure_time']} ({res})"
    assert "cheapest" in top["reason"].lower(), f"Expected price diff vs cheapest in reason: {top['reason']}"


def test_mumbai_goa_finale_price_bands():
    d_str = seed_start_date().isoformat()
    with atomic() as cur:
        cur.execute("UPDATE flights SET seats_left = 20 WHERE origin='BOM' AND destination='GOI' AND date=?", (d_str,))
    rows = query(
        "SELECT * FROM flights WHERE origin='BOM' AND destination='GOI' AND date=? ORDER BY price_per_person",
        (d_str,),
    )
    assert len(rows) == 3
    prices = [r["price_per_person"] for r in rows]
    assert 4000 <= prices[0] <= 5500, f"Cheapest BOM->GOI {prices[0]} not in 4000..5500"
    assert 5500 <= prices[1] <= 7500, f"Mid-day BOM->GOI {prices[1]} not in 5500..7500"
    assert 7500 <= prices[2] <= 10000, f"Premium BOM->GOI {prices[2]} not in 7500..10000"


def test_one_time_v2_flight_migration_preserves_booked_flights_and_is_idempotent():
    start = seed_start_date()
    d_str = start.isoformat()
    end_str = (start + timedelta(days=3)).isoformat()

    # Create trip, book 1 flight + 1 stay, cancel 1 activity
    tid = create_trip("Mumbai", "Goa", d_str, end_str, 80000, 2)["trip_id"]
    fl_booked = query_one("SELECT id, seats_left, price_per_person FROM flights WHERE origin='BOM' AND destination='GOI' AND date=? LIMIT 1", (d_str,))
    st = query_one("SELECT id FROM stays WHERE city='GOI' LIMIT 1")
    ac = query_one("SELECT id FROM activities WHERE city='GOI' LIMIT 1")
    bk_fl = book_item(tid, fl_booked["id"], date=d_str)
    book_item(tid, st["id"], check_in=d_str, check_out=end_str)
    bk_ac = book_item(tid, ac["id"], date=d_str)
    cancel_booking(tid, bk_ac["id"])

    seats_after = query_one("SELECT seats_left FROM flights WHERE id=?", (fl_booked["id"],))["seats_left"]
    bud_before = get_budget(tid)

    # Simulate pre-v2 DB state by deleting schema_meta version
    with atomic() as cur:
        cur.execute("DELETE FROM schema_meta WHERE key='flight_gen_version'")

    mig1 = migrate_catalog_if_needed()
    assert mig1["flight_v2_migrated"] is True

    # Booked flight must be completely untouched
    fl_after = query_one("SELECT seats_left, price_per_person FROM flights WHERE id=?", (fl_booked["id"],))
    assert fl_after["seats_left"] == seats_after
    assert fl_after["price_per_person"] == fl_booked["price_per_person"]
    assert get_budget(tid).spent == bud_before.spent

    # Second run must be a no-op (idempotent)
    mig2 = migrate_catalog_if_needed()
    assert mig2["flight_v2_migrated"] is False
