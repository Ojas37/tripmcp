"""
Deterministic seed data generation for TripPilot.
Generates flights, stays, and activities for 8 Indian cities.
Uses a fixed random seed so data is identical on every run.
"""

import json
import random
from datetime import date, timedelta

from config import (
    CITIES, AIRLINES, SEED_RANDOM_SEED, ACTIVITY_CATEGORIES,
    seed_start_date, seed_end_date,
)
from helpers import generate_flight_id, generate_stay_id, generate_activity_id
from db import get_connection, init_db, is_seeded

import logging
logger = logging.getLogger("trippilot.seed")


# ── Flight Templates ────────────────────────────────────────────────
# Deliberately varied: cheap early, mid-price mid-morning, premium noon, red-eye

FLIGHT_TEMPLATES = [
    # (departure_time, arrival_time_offset_min, price_tier, tags)
    ("05:30", 70, "cheap",    ["cheapest", "red_eye"]),
    ("06:45", 75, "cheap",    ["early_morning"]),
    ("08:15", 70, "mid",      []),
    ("10:00", 65, "mid",      []),
    ("11:40", 70, "mid_high", ["best_value"]),
    ("14:00", 75, "premium",  ["afternoon"]),
    ("17:30", 70, "mid_high", ["evening"]),
    ("20:00", 80, "mid",      ["late_evening"]),
    ("23:00", 90, "cheap",    ["red_eye"]),
]

# Base prices per route tier (varies by distance)
ROUTE_TIERS = {
    # (origin, dest) -> tier multiplier
    # Short routes
    "short": 1.0,
    "medium": 1.4,
    "long": 1.8,
}

# City pair distances (symmetric)
CITY_DISTANCES = {
    frozenset({"BOM", "GOI"}): "short",
    frozenset({"BOM", "DEL"}): "medium",
    frozenset({"BOM", "BLR"}): "medium",
    frozenset({"BOM", "JAI"}): "medium",
    frozenset({"BOM", "COK"}): "medium",
    frozenset({"BOM", "UDR"}): "medium",
    frozenset({"BOM", "MNL"}): "long",
    frozenset({"DEL", "GOI"}): "medium",
    frozenset({"DEL", "BLR"}): "medium",
    frozenset({"DEL", "JAI"}): "short",
    frozenset({"DEL", "COK"}): "long",
    frozenset({"DEL", "UDR"}): "short",
    frozenset({"DEL", "MNL"}): "medium",
    frozenset({"BLR", "GOI"}): "short",
    frozenset({"BLR", "COK"}): "short",
    frozenset({"BLR", "JAI"}): "medium",
    frozenset({"BLR", "UDR"}): "medium",
    frozenset({"BLR", "MNL"}): "long",
    frozenset({"GOI", "DEL"}): "medium",
    frozenset({"GOI", "COK"}): "short",
    frozenset({"GOI", "JAI"}): "medium",
    frozenset({"GOI", "UDR"}): "medium",
    frozenset({"GOI", "MNL"}): "long",
    frozenset({"JAI", "COK"}): "long",
    frozenset({"JAI", "UDR"}): "short",
    frozenset({"JAI", "MNL"}): "medium",
    frozenset({"COK", "UDR"}): "long",
    frozenset({"COK", "MNL"}): "long",
    frozenset({"UDR", "MNL"}): "medium",
}

PRICE_TIERS = {
    "cheap":    (2800, 3500),
    "mid":      (3800, 4500),
    "mid_high": (4200, 5200),
    "premium":  (5500, 6500),
}

TIER_MULTIPLIERS = {"short": 1.0, "medium": 1.3, "long": 1.7}


def _get_route_tier(origin: str, dest: str) -> str:
    key = frozenset({origin, dest})
    return CITY_DISTANCES.get(key, "medium")


def _calc_arrival(dep_time: str, offset_min: int) -> str:
    h, m = map(int, dep_time.split(":"))
    total = h * 60 + m + offset_min
    return f"{(total // 60) % 24:02d}:{total % 60:02d}"


# ── Stay Templates ──────────────────────────────────────────────────

STAY_DATA = {
    "GOI": [
        ("Sunset Beach Resort", "beachfront", "premium", 6500, 4.7, ["pool", "spa", "beach_access", "restaurant", "wifi"]),
        ("Ocean View Inn", "beachfront", "mid", 3800, 4.2, ["beach_access", "restaurant", "wifi"]),
        ("Goa Beach Hostel", "beachfront", "budget", 1200, 3.5, ["beach_access", "wifi"]),
        ("Panjim City Hotel", "city_centre", "mid", 2800, 4.0, ["restaurant", "wifi", "parking"]),
        ("Airport Comfort Stay", "near_airport", "budget", 1800, 3.2, ["wifi", "parking", "shuttle"]),
        ("Palm Grove Boutique", "beachfront", "mid", 3200, 4.4, ["pool", "beach_access", "wifi", "breakfast"]),
        ("Calangute Grand", "beachfront", "premium", 5800, 4.5, ["pool", "spa", "beach_access", "gym", "restaurant"]),
        ("Mapusa Budget Inn", "city_centre", "budget", 950, 3.0, ["wifi"]),
        ("Dona Paula Retreat", "beachfront", "mid", 3500, 4.3, ["beach_access", "pool", "wifi", "breakfast"]),
        ("Vasco Heritage", "near_airport", "mid", 2200, 3.8, ["wifi", "parking", "restaurant"]),
    ],
    "DEL": [
        ("The Imperial Delhi", "city_centre", "premium", 7500, 4.8, ["pool", "spa", "gym", "restaurant", "wifi"]),
        ("Connaught Place Hotel", "city_centre", "mid", 3500, 4.1, ["restaurant", "wifi"]),
        ("Delhi Budget Stay", "near_airport", "budget", 1500, 3.3, ["wifi", "shuttle"]),
        ("Karol Bagh Inn", "city_centre", "budget", 1200, 3.0, ["wifi"]),
        ("Aerocity Business Hotel", "near_airport", "mid", 3000, 4.0, ["wifi", "gym", "restaurant", "shuttle"]),
        ("South Delhi Boutique", "city_centre", "mid", 3200, 4.3, ["wifi", "breakfast", "parking"]),
        ("Old Delhi Heritage", "city_centre", "mid", 2800, 4.2, ["wifi", "restaurant", "heritage_building"]),
        ("IGI Comfort Suites", "near_airport", "premium", 5500, 4.4, ["pool", "gym", "restaurant", "shuttle", "wifi"]),
    ],
    "BOM": [
        ("Taj Sea View", "city_centre", "premium", 8000, 4.9, ["pool", "spa", "gym", "restaurant", "sea_view", "wifi"]),
        ("Bandra Business Hotel", "city_centre", "mid", 3800, 4.2, ["wifi", "restaurant", "gym"]),
        ("Andheri Budget Lodge", "near_airport", "budget", 1600, 3.1, ["wifi", "shuttle"]),
        ("Colaba Heritage Inn", "city_centre", "mid", 3200, 4.3, ["wifi", "restaurant", "heritage_building"]),
        ("Airport Transit Hotel", "near_airport", "mid", 2500, 3.8, ["wifi", "shuttle", "restaurant"]),
        ("Juhu Beach Hotel", "beachfront", "mid", 4200, 4.4, ["beach_access", "pool", "restaurant", "wifi"]),
        ("Marine Drive Luxury", "city_centre", "premium", 7000, 4.7, ["sea_view", "spa", "restaurant", "wifi"]),
        ("Powai Lake Resort", "city_centre", "mid", 3500, 4.1, ["pool", "gym", "wifi", "lake_view"]),
    ],
    "BLR": [
        ("Bangalore Palace Hotel", "city_centre", "premium", 6000, 4.6, ["pool", "spa", "gym", "restaurant", "wifi"]),
        ("MG Road Inn", "city_centre", "mid", 2800, 4.0, ["wifi", "restaurant"]),
        ("Whitefield Tech Stay", "city_centre", "mid", 2500, 3.9, ["wifi", "gym", "breakfast"]),
        ("Budget Bangalore", "near_airport", "budget", 1300, 3.2, ["wifi", "shuttle"]),
        ("Koramangala Boutique", "city_centre", "mid", 3000, 4.2, ["wifi", "breakfast", "rooftop"]),
        ("Airport Express Hotel", "near_airport", "mid", 2200, 3.7, ["wifi", "shuttle", "restaurant"]),
        ("Indiranagar Luxury", "city_centre", "premium", 5500, 4.5, ["pool", "spa", "wifi", "restaurant"]),
        ("HSR Layout Stay", "city_centre", "budget", 1100, 3.1, ["wifi"]),
    ],
    "JAI": [
        ("Jaipur Palace Heritage", "city_centre", "premium", 5500, 4.7, ["pool", "spa", "heritage_building", "restaurant", "wifi"]),
        ("Pink City Hotel", "city_centre", "mid", 2500, 4.1, ["wifi", "restaurant", "rooftop"]),
        ("Hawa Mahal View Inn", "city_centre", "mid", 2800, 4.3, ["wifi", "restaurant", "heritage_view"]),
        ("Jaipur Budget Stay", "city_centre", "budget", 900, 3.0, ["wifi"]),
        ("Amer Fort Resort", "city_centre", "premium", 4800, 4.5, ["pool", "restaurant", "fort_view", "wifi"]),
        ("Station Road Lodge", "near_airport", "budget", 1100, 3.2, ["wifi", "parking"]),
        ("C-Scheme Boutique", "city_centre", "mid", 2200, 4.0, ["wifi", "breakfast", "garden"]),
        ("Mansarovar Business", "near_airport", "mid", 1800, 3.6, ["wifi", "parking", "restaurant"]),
    ],
    "COK": [
        ("Fort Kochi Heritage", "city_centre", "premium", 5000, 4.6, ["heritage_building", "restaurant", "wifi", "garden"]),
        ("Marine Drive Hotel", "city_centre", "mid", 2800, 4.2, ["wifi", "restaurant", "sea_view"]),
        ("Backwater Resort", "beachfront", "premium", 5500, 4.5, ["pool", "backwater_view", "restaurant", "wifi"]),
        ("Ernakulam Budget", "city_centre", "budget", 1000, 3.1, ["wifi"]),
        ("Cherai Beach Stay", "beachfront", "mid", 2500, 4.0, ["beach_access", "wifi", "restaurant"]),
        ("Kochi Airport Hotel", "near_airport", "mid", 2000, 3.5, ["wifi", "shuttle"]),
        ("Jew Town Boutique", "city_centre", "mid", 3000, 4.4, ["heritage_building", "wifi", "breakfast"]),
        ("Willingdon Island Inn", "city_centre", "mid", 2200, 3.8, ["wifi", "restaurant", "parking"]),
    ],
    "UDR": [
        ("Lake Pichola Palace", "city_centre", "premium", 6500, 4.8, ["lake_view", "spa", "pool", "restaurant", "wifi"]),
        ("Udaipur Heritage Inn", "city_centre", "mid", 2500, 4.3, ["heritage_building", "wifi", "rooftop", "lake_view"]),
        ("City Palace View Hotel", "city_centre", "mid", 3000, 4.2, ["wifi", "restaurant", "palace_view"]),
        ("Budget Udaipur", "city_centre", "budget", 800, 3.0, ["wifi"]),
        ("Fateh Sagar Resort", "city_centre", "mid", 2800, 4.1, ["pool", "wifi", "lake_view", "restaurant"]),
        ("Haldighati Road Stay", "near_airport", "budget", 1200, 3.3, ["wifi", "parking"]),
        ("Sajjangarh View", "city_centre", "premium", 5000, 4.5, ["pool", "fort_view", "spa", "wifi"]),
        ("Ambrai Boutique", "city_centre", "mid", 2200, 4.0, ["wifi", "lake_view", "breakfast"]),
    ],
    "MNL": [
        ("Manali Hilltop Resort", "city_centre", "premium", 5500, 4.6, ["mountain_view", "spa", "restaurant", "wifi", "bonfire"]),
        ("Mall Road Hotel", "city_centre", "mid", 2500, 4.0, ["wifi", "restaurant", "mountain_view"]),
        ("Old Manali Cottage", "city_centre", "mid", 1800, 4.3, ["wifi", "garden", "mountain_view", "breakfast"]),
        ("Backpacker Hostel Manali", "city_centre", "budget", 700, 3.2, ["wifi", "bonfire"]),
        ("Solang Valley Resort", "city_centre", "premium", 4800, 4.4, ["mountain_view", "pool", "restaurant", "wifi"]),
        ("Vashisht Hot Springs Stay", "city_centre", "mid", 1500, 3.9, ["hot_springs", "wifi", "mountain_view"]),
        ("Hadimba Road Inn", "city_centre", "budget", 1000, 3.4, ["wifi", "mountain_view"]),
        ("Naggar Castle View", "city_centre", "mid", 2200, 4.1, ["heritage_building", "wifi", "mountain_view", "garden"]),
    ],
}


# ── Activity Templates ──────────────────────────────────────────────

ACTIVITY_DATA = {
    "GOI": [
        ("Beach Sunset Walk at Calangute", "beach", 200, 2.0, "evening", 4.5, 50),
        ("Scuba Diving at Grande Island", "water_sports", 3500, 4.0, "morning", 4.7, 12),
        ("Parasailing at Baga Beach", "water_sports", 1500, 1.0, "morning", 4.3, 20),
        ("Jet Skiing at Candolim", "water_sports", 800, 0.5, "afternoon", 4.0, 30),
        ("Old Goa Church Tour", "culture", 500, 3.0, "morning", 4.4, 40),
        ("Spice Plantation Visit", "nature", 800, 3.0, "morning", 4.2, 25),
        ("Goan Cooking Class", "food", 1200, 3.0, "afternoon", 4.6, 15),
        ("Dudhsagar Waterfall Trek", "nature", 1800, 8.0, "full_day", 4.5, 20),
        ("Casino Night on Mandovi", "adventure", 2500, 4.0, "evening", 4.1, 50),
        ("Kayaking in Backwaters", "water_sports", 1000, 2.5, "morning", 4.3, 15),
        ("Anjuna Flea Market Tour", "culture", 300, 3.0, "afternoon", 3.8, 60),
        ("Dolphin Watching Cruise", "nature", 700, 2.0, "morning", 4.4, 30),
    ],
    "DEL": [
        ("Red Fort Guided Tour", "culture", 600, 3.0, "morning", 4.5, 40),
        ("Chandni Chowk Food Walk", "food", 800, 3.0, "evening", 4.7, 20),
        ("Qutub Minar Visit", "culture", 400, 2.0, "afternoon", 4.3, 50),
        ("Humayun's Tomb Tour", "culture", 500, 2.0, "morning", 4.4, 40),
        ("Delhi Street Art Walk", "culture", 700, 2.5, "afternoon", 4.1, 25),
        ("Lodhi Garden Nature Walk", "nature", 200, 1.5, "morning", 4.0, 60),
        ("India Gate Evening Stroll", "culture", 100, 1.0, "evening", 3.9, 100),
        ("Hauz Khas Village Tour", "culture", 500, 2.5, "afternoon", 4.2, 30),
        ("Paranthe Wali Gali Food Tour", "food", 600, 2.0, "morning", 4.6, 20),
        ("Akshardham Temple Visit", "culture", 300, 3.0, "afternoon", 4.5, 50),
    ],
    "BOM": [
        ("Gateway of India Boat Ride", "culture", 400, 1.5, "afternoon", 4.2, 40),
        ("Dharavi Walking Tour", "culture", 600, 3.0, "morning", 4.6, 20),
        ("Elephanta Caves Day Trip", "culture", 800, 5.0, "full_day", 4.4, 30),
        ("Marine Drive Sunset Walk", "nature", 100, 1.5, "evening", 4.3, 100),
        ("Bollywood Studio Tour", "culture", 1200, 4.0, "morning", 4.1, 25),
        ("Juhu Beach Food Tour", "food", 500, 2.0, "evening", 4.5, 20),
        ("Colaba Market Shopping", "culture", 200, 2.5, "afternoon", 3.8, 60),
        ("Sanjay Gandhi National Park Trek", "nature", 600, 4.0, "morning", 4.2, 25),
        ("Mumbai Heritage Walk", "culture", 700, 3.0, "morning", 4.4, 30),
        ("Street Food Trail - Mohammed Ali Road", "food", 400, 2.5, "evening", 4.7, 15),
    ],
    "BLR": [
        ("Bangalore Palace Tour", "culture", 500, 2.0, "morning", 4.1, 40),
        ("Cubbon Park Nature Walk", "nature", 200, 1.5, "morning", 4.0, 60),
        ("Microbrewery Hopping", "food", 1500, 4.0, "evening", 4.3, 15),
        ("Nandi Hills Sunrise Trip", "nature", 800, 5.0, "full_day", 4.5, 25),
        ("Lalbagh Botanical Garden", "nature", 300, 2.0, "afternoon", 4.2, 50),
        ("VV Puram Food Street Tour", "food", 400, 2.0, "evening", 4.6, 20),
        ("Tipu Sultan Fort Visit", "culture", 350, 1.5, "afternoon", 3.9, 40),
        ("Bangalore Art Walk", "culture", 600, 2.5, "afternoon", 4.0, 25),
        ("Innovative Film City", "adventure", 1000, 6.0, "full_day", 3.8, 30),
        ("Ulsoor Lake Kayaking", "water_sports", 700, 1.5, "morning", 4.1, 15),
    ],
    "JAI": [
        ("Amber Fort Elephant Ride", "culture", 1200, 3.0, "morning", 4.3, 20),
        ("City Palace Museum Tour", "culture", 700, 2.5, "morning", 4.5, 40),
        ("Hawa Mahal Walk", "culture", 300, 1.0, "afternoon", 4.2, 60),
        ("Jaipur Cooking Class", "food", 1000, 3.0, "afternoon", 4.4, 12),
        ("Hot Air Balloon Ride", "adventure", 5000, 1.5, "morning", 4.8, 8),
        ("Nahargarh Fort Sunset", "nature", 400, 2.5, "evening", 4.6, 40),
        ("Johari Bazaar Shopping", "culture", 200, 2.0, "afternoon", 3.7, 60),
        ("Block Printing Workshop", "culture", 800, 2.5, "afternoon", 4.3, 15),
        ("Chokhi Dhani Village Dinner", "food", 1500, 4.0, "evening", 4.5, 30),
        ("Jantar Mantar Astronomy Tour", "culture", 500, 1.5, "morning", 4.1, 40),
    ],
    "COK": [
        ("Chinese Fishing Nets Tour", "culture", 300, 1.5, "afternoon", 4.2, 40),
        ("Backwater Houseboat Cruise", "nature", 2500, 6.0, "full_day", 4.7, 10),
        ("Fort Kochi Heritage Walk", "culture", 400, 2.5, "morning", 4.5, 25),
        ("Kathakali Dance Show", "culture", 600, 2.0, "evening", 4.6, 30),
        ("Spice Market Tour", "food", 300, 2.0, "morning", 4.1, 30),
        ("Cherai Beach Day", "beach", 200, 4.0, "full_day", 4.0, 50),
        ("Kerala Cooking Class", "food", 1200, 3.0, "afternoon", 4.5, 12),
        ("Mattancherry Palace Visit", "culture", 400, 1.5, "morning", 4.3, 40),
        ("Sunset Cruise on Lake", "nature", 800, 2.0, "evening", 4.4, 20),
        ("Village Canoe Ride", "nature", 500, 2.0, "morning", 4.2, 20),
    ],
    "UDR": [
        ("Lake Pichola Boat Ride", "nature", 800, 1.5, "afternoon", 4.7, 25),
        ("City Palace Tour", "culture", 600, 2.5, "morning", 4.6, 40),
        ("Jagdish Temple Visit", "culture", 200, 1.0, "morning", 4.2, 60),
        ("Sajjangarh Monsoon Palace", "culture", 400, 2.0, "afternoon", 4.3, 30),
        ("Udaipur Cooking Class", "food", 1000, 3.0, "afternoon", 4.4, 12),
        ("Vintage Car Museum", "culture", 500, 1.5, "morning", 4.0, 30),
        ("Folk Dance Evening Show", "culture", 600, 2.0, "evening", 4.5, 40),
        ("Shilpgram Crafts Village", "culture", 300, 2.0, "afternoon", 4.1, 50),
        ("Fateh Sagar Lake Walk", "nature", 100, 1.5, "evening", 4.0, 100),
        ("Haldighati Heritage Tour", "culture", 900, 5.0, "full_day", 4.2, 20),
    ],
    "MNL": [
        ("Solang Valley Adventure Sports", "adventure", 2000, 5.0, "full_day", 4.5, 20),
        ("Hadimba Temple Visit", "culture", 200, 1.0, "morning", 4.3, 60),
        ("Rohtang Pass Day Trip", "nature", 1500, 8.0, "full_day", 4.6, 15),
        ("Old Manali Cafe Hopping", "food", 500, 3.0, "afternoon", 4.2, 25),
        ("River Rafting on Beas", "adventure", 1200, 2.5, "morning", 4.4, 15),
        ("Paragliding at Gulaba", "adventure", 2500, 1.0, "morning", 4.7, 10),
        ("Vashisht Hot Springs Soak", "wellness", 300, 2.0, "afternoon", 4.0, 30),
        ("Naggar Castle Art Gallery", "culture", 400, 2.0, "afternoon", 4.1, 30),
        ("Jogini Waterfall Trek", "nature", 500, 4.0, "morning", 4.3, 25),
        ("Tibetan Monastery Visit", "culture", 200, 1.5, "morning", 4.2, 40),
        ("Camping at Hampta Pass", "adventure", 3000, 8.0, "full_day", 4.6, 10),
        ("Mall Road Evening Walk", "nature", 100, 1.5, "evening", 3.8, 100),
    ],
}


def _generate_flights_range(cursor, rng: random.Random, start_dt: date, end_dt: date) -> int:
    """Insert flights for all city pairs from start_dt to end_dt (inclusive)."""
    city_codes = list(CITIES.keys())
    flight_count = 0
    for origin in city_codes:
        for dest in city_codes:
            if origin == dest:
                continue

            route_tier = _get_route_tier(origin, dest)
            multiplier = TIER_MULTIPLIERS[route_tier]

            num_flights = rng.randint(3, 6)
            templates = rng.sample(FLIGHT_TEMPLATES, min(num_flights, len(FLIGHT_TEMPLATES)))

            current = start_dt
            while current <= end_dt:
                for seq, (dep_time, offset, price_tier, base_tags) in enumerate(templates, 1):
                    low, high = PRICE_TIERS[price_tier]
                    base_price = rng.randint(low, high)
                    price = round(int(base_price * multiplier) / 100) * 100

                    arrival = _calc_arrival(dep_time, offset + rng.randint(-10, 10))
                    seats = rng.choice([40, 60, 80, 120, 150, 180])
                    seats_left = rng.randint(0, seats) if rng.random() < 0.1 else rng.randint(5, seats)

                    flight_id = generate_flight_id(origin, dest, current.isoformat(), seq)
                    airline = rng.choice(AIRLINES)
                    tags = json.dumps(base_tags)

                    cursor.execute(
                        "INSERT OR IGNORE INTO flights VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (flight_id, origin, dest, current.isoformat(), dep_time, arrival,
                         airline, price, seats, seats_left, tags)
                    )
                    flight_count += 1

                current += timedelta(days=1)
    return flight_count


def seed_database():
    """Generate and insert all seed data. Deterministic and idempotent under atomic()."""
    from db import atomic

    rng = random.Random(SEED_RANDOM_SEED)
    start = seed_start_date()
    end = seed_end_date()

    with atomic() as cursor:
        existing = cursor.execute("SELECT COUNT(*) as cnt FROM flights").fetchone()
        if existing and existing["cnt"] > 0:
            logger.info("Database already seeded; skipping.")
            return

        logger.info("Seeding database...")
        flight_count = _generate_flights_range(cursor, rng, start, end)
        logger.info(f"  Flights: {flight_count}")

        stay_count = 0
        for city, hotels in STAY_DATA.items():
            for seq, (name, area, category, price, rating, amenities) in enumerate(hotels, 1):
                stay_id = generate_stay_id(city, seq)
                rooms_total = rng.randint(10, 50)
                rooms_left = rng.randint(3, rooms_total)
                cursor.execute(
                    "INSERT INTO stays VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (stay_id, city, name, area, category, price, rating,
                     json.dumps(amenities), rooms_total, rooms_left)
                )
                stay_count += 1
        logger.info(f"  Stays: {stay_count}")

        activity_count = 0
        for city, acts in ACTIVITY_DATA.items():
            for seq, (name, category, price, duration, slot, rating, spots) in enumerate(acts, 1):
                act_id = generate_activity_id(city, seq)
                spots_left = rng.randint(3, spots)
                cursor.execute(
                    "INSERT INTO activities VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (act_id, city, name, category, price, duration, slot,
                     '["mon","tue","wed","thu","fri","sat","sun"]',
                     spots, spots_left, rating)
                )
                activity_count += 1
        logger.info(f"  Activities: {activity_count}")

    logger.info(f"Seed complete: {flight_count} flights, {stay_count} stays, {activity_count} activities")


def extend_flight_window_if_needed(min_days_ahead: int = 45) -> int:
    """Extend flight seed window up to today+120d if fewer than `min_days_ahead` days remain.
    Never touches existing trips, bookings, or existing inventory counters.
    Returns number of flights added.
    """
    from datetime import datetime as _dt
    from db import atomic

    today_ist = seed_start_date()
    target_end = seed_end_date()

    with atomic() as cursor:
        row = cursor.execute("SELECT MAX(date) as max_date FROM flights").fetchone()
        if not row or not row["max_date"]:
            return 0
        max_dt = _dt.strptime(row["max_date"], "%Y-%m-%d").date()
        if (max_dt - today_ist).days >= min_days_ahead:
            return 0

        ext_start = max_dt + timedelta(days=1)
        if ext_start > target_end:
            return 0

        rng = random.Random(SEED_RANDOM_SEED + 1)
        added = _generate_flights_range(cursor, rng, ext_start, target_end)
        logger.info(f"Extended flight window {ext_start}..{target_end}: added {added} flights")
        return added


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    init_db()
    if not is_seeded():
        seed_database()
        print("Database seeded successfully.")
    else:
        print("Database already seeded.")
