"""
Regression tests for TripPilot catalog expansion, template seeding,
distance-scaled flights, incremental migration, fuzzy/region resolution,
and describe_capabilities.
"""
import pytest
import config


# ── Step 1: City Catalog ─────────────────────────────────────────────

EXPECTED_EXISTING_CODES = {"BOM", "DEL", "BLR", "GOI", "JAI", "COK", "UDR", "MNL"}
EXPECTED_NEW_CITIES = {
    "Agra", "Varanasi", "Rishikesh", "Shimla", "Leh", "Darjeeling",
    "Port Blair", "Munnar", "Ooty", "Mysuru", "Hyderabad", "Chennai",
    "Kolkata", "Pune", "Ahmedabad", "Amritsar",
}
VALID_CITY_TYPES = {"beach", "hill", "heritage", "metro", "spiritual", "nature"}
VALID_PRICE_TIERS = {"budget", "mid", "premium"}
VALID_PREF_FLAGS = {
    "beach", "water_sports", "culture", "nature",
    "adventure", "food", "wellness", "nightlife",
}


def test_city_catalog_has_all_24_cities_and_schema():
    assert hasattr(config, "CITY_CATALOG"), "config.CITY_CATALOG must exist"
    catalog = config.CITY_CATALOG
    assert len(catalog) >= 24

    # Existing codes must be unchanged
    assert EXPECTED_EXISTING_CODES.issubset(set(catalog.keys()))

    # All 16 new cities must be present by display name
    names = {entry["name"] for entry in catalog.values()}
    assert EXPECTED_NEW_CITIES.issubset(names)

    for code, entry in catalog.items():
        assert entry["code"] == code
        assert isinstance(entry["name"], str) and entry["name"]
        assert isinstance(entry["aliases"], list)
        assert entry["type"] in VALID_CITY_TYPES
        assert entry["price_tier"] in VALID_PRICE_TIERS
        assert isinstance(entry["price_multiplier"], (int, float)) and entry["price_multiplier"] > 0
        assert isinstance(entry["flags"], list) and len(entry["flags"]) > 0
        assert set(entry["flags"]).issubset(VALID_PREF_FLAGS)
        assert isinstance(entry["lat"], (int, float))
        assert isinstance(entry["lon"], (int, float))


def test_existing_city_codes_and_aliases_preserved():
    assert config.CITIES["BOM"] == "Mumbai"
    assert config.CITIES["GOI"] == "Goa"
    assert config.CITY_NAME_TO_CODE["bombay"] == "BOM"
    assert config.CITY_NAME_TO_CODE["panjim"] == "GOI"
    assert config.CITY_NAME_TO_CODE["bangalore"] == "BLR"
    assert config.CITY_NAME_TO_CODE["cochin"] == "COK"
    # New aliases
    assert config.CITY_NAME_TO_CODE["mysore"] == config.CITY_NAME_TO_CODE["mysuru"]
    assert config.CITY_NAME_TO_CODE["calcutta"] == config.CITY_NAME_TO_CODE["kolkata"]
    assert config.CITY_NAME_TO_CODE["madras"] == config.CITY_NAME_TO_CODE["chennai"]
    assert config.CITY_NAME_TO_CODE["banaras"] == config.CITY_NAME_TO_CODE["varanasi"]


# ── Step 2: Seed Generation, Distance Flights, & Incremental Migration ──

def test_every_city_has_8_to_10_stays_and_10_to_12_fit_activities():
    from db import query
    for code, info in config.CITY_CATALOG.items():
        stays = query("SELECT * FROM stays WHERE city=?", (code,))
        assert 8 <= len(stays) <= 10, f"{code} has {len(stays)} stays"
        cats = {s["category"] for s in stays}
        assert {"budget", "mid", "premium"}.issubset(cats), f"{code} missing tier: {cats}"

        acts = query("SELECT * FROM activities WHERE city=?", (code,))
        assert 10 <= len(acts) <= 12, f"{code} has {len(acts)} activities"
        act_cats = {a["category"] for a in acts}
        if "water_sports" not in info["flags"] and code not in ("BLR",):
            assert "water_sports" not in act_cats, f"{code} should not have water_sports"
        if code == "SML":
            assert "water_sports" not in act_cats


def test_existing_city_ids_and_mumbai_goa_preserved():
    from db import query_one
    assert query_one("SELECT name FROM stays WHERE id='ST-GOI-001'")["name"] == "Sunset Beach Resort"
    assert query_one("SELECT name FROM stays WHERE id='ST-GOI-006'")["name"] == "Palm Grove Boutique"
    assert query_one("SELECT name FROM activities WHERE id='AC-GOI-001'") is not None


def test_flights_every_pair_3_per_day_90d_and_distance_scaled():
    from db import query, query_one
    from helpers import seed_start_date, seed_end_date

    start = seed_start_date().isoformat()
    end = seed_end_date().isoformat()

    # Every ordered pair has 3 flights on start date
    pair_cnt = query_one(
        "SELECT COUNT(DISTINCT origin || '->' || destination) AS c FROM flights WHERE date=?",
        (start,),
    )["c"]
    n = len(config.CITY_CATALOG)
    assert pair_cnt == n * (n - 1)

    goi_cnt = query_one(
        "SELECT COUNT(*) AS c FROM flights WHERE origin='BOM' AND destination='GOI' AND date=?",
        (start,),
    )["c"]
    assert goi_cnt == 3

    max_dt = query_one("SELECT MAX(date) AS m FROM flights")["m"]
    assert max_dt == end

    avg_goi = query_one(
        "SELECT AVG(price_per_person) AS a FROM flights WHERE origin='BOM' AND destination='GOI' AND date=?",
        (start,),
    )["a"]
    avg_leh = query_one(
        "SELECT AVG(price_per_person) AS a FROM flights WHERE origin='BOM' AND destination='LEH' AND date=?",
        (start,),
    )["a"]
    assert avg_goi < avg_leh, f"Expected BOM->GOI ({avg_goi}) < BOM->LEH ({avg_leh})"


def test_fresh_seed_performance_budget_under_15s_and_80mb(tmp_path):
    import os
    import time
    from db import init_db, reset_connection
    from seed import seed_database

    db_file = tmp_path / "perf.db"
    reset_connection()
    init_db(str(db_file))
    t0 = time.perf_counter()
    seed_database()
    elapsed = time.perf_counter() - t0
    size_mb = os.path.getsize(db_file) / (1024 * 1024)
    reset_connection()

    assert elapsed < 15.0, f"Seed took {elapsed:.2f}s (budget < 15s)"
    assert size_mb < 80.0, f"DB size {size_mb:.2f} MB (budget < 80 MB)"


def test_incremental_migration_preserves_existing_trips_and_inventory(tmp_path):
    from datetime import timedelta
    from db import atomic, init_db, query, query_one, reset_connection
    from helpers import seed_start_date
    from seed import migrate_catalog_if_needed
    from services.trip import create_trip
    from services.booking import book_item

    # Start from a fresh DB, then strip all non-legacy cities to simulate an old-code DB
    old_codes = ("BOM", "DEL", "BLR", "GOI", "JAI", "COK", "UDR", "MNL")
    placeholders = ",".join("?" for _ in old_codes)
    with atomic() as cur:
        cur.execute(f"DELETE FROM flights WHERE origin NOT IN ({placeholders}) OR destination NOT IN ({placeholders})", old_codes + old_codes)
        cur.execute(f"DELETE FROM stays WHERE city NOT IN ({placeholders})", old_codes)
        cur.execute(f"DELETE FROM activities WHERE city NOT IN ({placeholders})", old_codes)

    start = seed_start_date()
    tid = create_trip("Mumbai", "Goa", start.isoformat(), (start + timedelta(days=3)).isoformat(), 60000, 2)["trip_id"]
    fl = query_one("SELECT id, seats_left FROM flights WHERE origin='BOM' AND destination='GOI' AND date=? LIMIT 1", (start.isoformat(),))
    bk = book_item(tid, fl["id"], date=start.isoformat())
    seats_after = query_one("SELECT seats_left FROM flights WHERE id=?", (fl["id"],))["seats_left"]
    assert seats_after == fl["seats_left"] - 2

    # Run incremental migration
    added = migrate_catalog_if_needed()
    assert added["cities_added"] == 16
    assert added["flights"] > 0

    # All 24 cities now present
    assert query_one("SELECT COUNT(DISTINCT city) AS c FROM stays")["c"] == len(config.CITY_CATALOG)
    assert query_one("SELECT COUNT(DISTINCT city) AS c FROM activities")["c"] == len(config.CITY_CATALOG)
    assert query_one("SELECT COUNT(*) AS c FROM flights WHERE origin='BOM' AND destination='LEH' AND date=?", (start.isoformat(),))["c"] == 3

    # Existing trip, booking, and inventory counter untouched
    assert query_one("SELECT COUNT(*) AS c FROM trips WHERE id=?", (tid,))["c"] == 1
    assert query_one("SELECT status FROM bookings WHERE id=?", (bk["id"],))["status"] == "active"
    assert query_one("SELECT seats_left FROM flights WHERE id=?", (fl["id"],))["seats_left"] == seats_after


# ── Step 3: Unsupported / Misspelled / Region Destinations ───────────

def test_exact_alias_and_fuzzy_resolution_in_create_and_search():
    from datetime import timedelta
    from helpers import seed_start_date
    import server

    start = seed_start_date()
    end = start + timedelta(days=3)

    # Case-insensitive & aliases
    for origin, dest in [("Bombay", "goa"), ("BOM", "Panjim")]:
        res = server.create_trip(origin, dest, start.isoformat(), end.isoformat(), 50000, 2)
        assert res["ok"] is True

    # Fuzzy match: "Banglore" -> Bengaluru, proceeds and mentions matched city in message
    res_fuzzy = server.create_trip("Mumbai", "Banglore", start.isoformat(), end.isoformat(), 50000, 2)
    assert res_fuzzy["ok"] is True
    assert "Bengaluru" in res_fuzzy["message"]
    assert "Banglore" in res_fuzzy["message"]

    tid = res_fuzzy["data"]["trip_id"]
    fl = server.search_flights(tid, "Mumbai", "Banglore", start.isoformat())
    assert fl["ok"] is True and "Bengaluru" in fl["message"]

    st = server.search_stays(tid, "Banglore", start.isoformat(), end.isoformat())
    assert st["ok"] is True and "Bengaluru" in st["message"]

    ac = server.search_activities(tid, "Banglore")
    assert ac["ok"] is True and "Bengaluru" in ac["message"]


@pytest.mark.parametrize("region,expected_cities", [
    ("Kerala", ["Kochi", "Munnar"]),
    ("Himachal", ["Shimla", "Manali"]),
    ("Ladakh", ["Leh"]),
    ("Andaman", ["Port Blair"]),
])
def test_region_names_suggest_cities_with_helpful_error(region, expected_cities):
    from datetime import timedelta
    from helpers import seed_start_date
    import server

    start = seed_start_date()
    end = start + timedelta(days=3)
    base_tid = server.create_trip("Mumbai", "Goa", start.isoformat(), end.isoformat(), 50000, 2)["data"]["trip_id"]

    calls = [
        server.create_trip("Mumbai", region, start.isoformat(), end.isoformat(), 50000, 2),
        server.search_flights(base_tid, "Mumbai", region, start.isoformat()),
        server.search_stays(base_tid, region, start.isoformat(), end.isoformat()),
        server.search_activities(base_tid, region),
    ]
    for r in calls:
        assert r["ok"] is False
        assert r["error_code"] == "UNSUPPORTED_ROUTE"
        for city in expected_cities:
            assert city in r["message"], f"{city} missing for {region}: {r['message']}"
        assert r["next_hint"]


@pytest.mark.parametrize("place,expected_alt", [
    ("Bali", "Goa"),
    ("Paris", "Jaipur"),
])
def test_unsupported_international_destinations_return_alternatives_and_grouped_cities(place, expected_alt):
    from datetime import timedelta
    from helpers import seed_start_date
    import server

    start = seed_start_date()
    end = start + timedelta(days=3)
    base_tid = server.create_trip("Mumbai", "Goa", start.isoformat(), end.isoformat(), 50000, 2)["data"]["trip_id"]

    for r in [
        server.create_trip("Mumbai", place, start.isoformat(), end.isoformat(), 50000, 2),
        server.search_flights(base_tid, "Mumbai", place, start.isoformat()),
        server.search_stays(base_tid, place, start.isoformat(), end.isoformat()),
        server.search_activities(base_tid, place),
    ]:
        assert r["ok"] is False
        assert r["error_code"] == "UNSUPPORTED_ROUTE"
        assert place in r["message"]
        assert expected_alt in r["message"]
        assert "Beach:" in r["message"] or "beach:" in r["message"].lower()
        assert r["next_hint"]


# ── Step 4: describe_capabilities ────────────────────────────────────

def test_describe_capabilities_grouped_workflow_first():
    import server
    res = server.describe_capabilities()
    assert res["ok"] is True
    data = res["data"]
    keys = list(data.keys())
    assert keys[0] == "workflow", f"Expected workflow first, got {keys}"
    assert "destinations_by_type" in data
    grouped = data["destinations_by_type"]
    total_cities = sum(len(v) for v in grouped.values())
    assert total_cities == len(config.CITY_CATALOG)
    for city_list in grouped.values():
        for entry in city_list:
            assert "code" in entry and "name" in entry and "description" in entry
    assert "date_range" in data
    assert "limitations" in data



