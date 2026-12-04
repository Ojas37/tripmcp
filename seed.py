"""
Deterministic seed data generation for TripPilot.
Generates flights, stays, and activities for 8 Indian cities.
Uses a fixed random seed so data is identical on every run.
"""

import hashlib
import json
import math
import random
from datetime import date, timedelta

from config import (
    CITIES, CITY_CATALOG, AIRLINES, SEED_RANDOM_SEED, ACTIVITY_CATEGORIES,
    seed_start_date, seed_end_date,
)
from helpers import generate_flight_id, generate_stay_id, generate_activity_id
from db import get_connection, init_db, is_seeded

import logging
logger = logging.getLogger("trippilot.seed")

FLIGHTS_PER_ROUTE_PER_DAY = 3
FLIGHT_GEN_VERSION = "2"


# ── Flight Templates (Stratified by Tier & Time Window) ─────────────

CHEAP_FLIGHT_TEMPLATES = [
    ("05:30", 70, "cheap", ["cheapest", "red_eye"]),
    ("06:45", 75, "cheap", ["early_morning"]),
    ("23:00", 90, "cheap", ["red_eye"]),
]

MIDDAY_FLIGHT_TEMPLATES = [
    ("10:00", 65, "mid",      []),
    ("11:40", 70, "mid_high", ["best_value"]),
    ("13:15", 70, "mid_high", ["best_value"]),
]

PREMIUM_FLIGHT_TEMPLATES = [
    ("14:30", 75, "premium", ["afternoon"]),
    ("17:30", 70, "premium", ["evening"]),
    ("19:45", 80, "premium", ["evening"]),
]

FLIGHT_TEMPLATES = CHEAP_FLIGHT_TEMPLATES + MIDDAY_FLIGHT_TEMPLATES + PREMIUM_FLIGHT_TEMPLATES

PRICE_TIERS = {
    "cheap":    (3100, 3900),
    "mid":      (4300, 5000),
    "mid_high": (4600, 5500),
    "premium":  (6000, 7400),
}


def _stable_route_date_hash(origin: str, dest: str, d_str: str) -> int:
    """Deterministic cross-process hash of (origin, dest, date)."""
    digest = hashlib.sha256(f"{origin}:{dest}:{d_str}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def _distance_km(origin: str, dest: str) -> float:
    """Great-circle Haversine distance in km between two catalog cities."""
    o = CITY_CATALOG.get(origin)
    d = CITY_CATALOG.get(dest)
    if not o or not d:
        return 900.0
    lat1, lon1 = math.radians(o["lat"]), math.radians(o["lon"])
    lat2, lon2 = math.radians(d["lat"]), math.radians(d["lon"])
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 6371.0 * 2.0 * math.asin(min(1.0, math.sqrt(a)))


def _distance_multiplier(origin: str, dest: str) -> float:
    """Scale flight price smoothly by distance proxy (BOM->GOI < BOM->LEH)."""
    km = _distance_km(origin, dest)
    return max(1.0, round(0.85 + (km / 950.0), 2))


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


# ── Template Generators for Expanded Cities ──────────────────────────

_STAY_TEMPLATES_BY_TYPE = {
    "beach": [
        ("{city} Coastal Grand Resort", "beachfront", "premium", 6200, 4.7, ["pool", "spa", "beach_access", "restaurant", "wifi"]),
        ("{city} Palms Luxury Suites", "beachfront", "premium", 5400, 4.5, ["pool", "beach_access", "breakfast", "wifi"]),
        ("{city} Bayfront Boutique", "beachfront", "mid", 3400, 4.3, ["beach_access", "breakfast", "wifi", "pool"]),
        ("{city} Shoreline Inn", "beachfront", "mid", 2900, 4.1, ["beach_access", "restaurant", "wifi"]),
        ("{city} Harbour View Hotel", "city_centre", "mid", 2600, 4.0, ["restaurant", "wifi", "parking"]),
        ("{city} Coral Garden Stay", "city_centre", "mid", 2400, 3.9, ["wifi", "garden", "breakfast"]),
        ("{city} Backpacker Beach Hostel", "beachfront", "budget", 1100, 3.4, ["beach_access", "wifi"]),
        ("{city} Central Budget Inn", "city_centre", "budget", 1000, 3.2, ["wifi", "parking"]),
        ("{city} Airport Transit Lodge", "near_airport", "budget", 1400, 3.5, ["wifi", "shuttle"]),
    ],
    "hill": [
        ("{city} Pine Ridge Resort", "city_centre", "premium", 5800, 4.7, ["mountain_view", "spa", "restaurant", "wifi", "bonfire"]),
        ("{city} Cloudscape Retreat", "city_centre", "premium", 5000, 4.5, ["mountain_view", "pool", "breakfast", "wifi"]),
        ("{city} Mall Road Heritage Inn", "city_centre", "mid", 2800, 4.3, ["mountain_view", "heritage_building", "wifi", "breakfast"]),
        ("{city} Mist Valley Cottage", "city_centre", "mid", 2400, 4.2, ["mountain_view", "garden", "wifi"]),
        ("{city} Cedar View Hotel", "city_centre", "mid", 2200, 4.0, ["mountain_view", "restaurant", "wifi"]),
        ("{city} Tea Estate Bungalow", "city_centre", "mid", 3000, 4.4, ["garden", "breakfast", "wifi"]),
        ("{city} Hilltop Backpackers", "city_centre", "budget", 900, 3.4, ["wifi", "bonfire"]),
        ("{city} Ridge Budget Lodge", "city_centre", "budget", 1100, 3.2, ["wifi"]),
        ("{city} Valley Transit Stay", "near_airport", "budget", 1300, 3.5, ["wifi", "parking"]),
    ],
    "heritage": [
        ("{city} Royal Haveli Palace", "city_centre", "premium", 6000, 4.8, ["heritage_building", "pool", "spa", "restaurant", "wifi"]),
        ("{city} Grand Heritage Resort", "city_centre", "premium", 5200, 4.6, ["heritage_building", "pool", "restaurant", "wifi"]),
        ("{city} Old Town Courtyard Inn", "city_centre", "mid", 2800, 4.3, ["heritage_building", "rooftop", "wifi", "breakfast"]),
        ("{city} Fort View Boutique", "city_centre", "mid", 3100, 4.2, ["fort_view", "restaurant", "wifi"]),
        ("{city} Central Residency", "city_centre", "mid", 2400, 4.0, ["restaurant", "wifi", "parking"]),
        ("{city} Garden Pavilion Hotel", "city_centre", "mid", 2200, 3.9, ["garden", "wifi", "breakfast"]),
        ("{city} Heritage Backpacker Stay", "city_centre", "budget", 950, 3.3, ["wifi"]),
        ("{city} Bazaar Budget Inn", "city_centre", "budget", 1100, 3.1, ["wifi", "parking"]),
        ("{city} Station Comfort Lodge", "near_airport", "budget", 1300, 3.4, ["wifi", "shuttle"]),
    ],
    "spiritual": [
        ("{city} Riverfront Sanctuary", "city_centre", "premium", 5200, 4.7, ["spa", "garden", "restaurant", "wifi", "breakfast"]),
        ("{city} Sacred Grove Resort", "city_centre", "premium", 4600, 4.5, ["pool", "spa", "wifi", "restaurant"]),
        ("{city} Ghat View Heritage Inn", "city_centre", "mid", 2600, 4.4, ["heritage_building", "rooftop", "wifi", "breakfast"]),
        ("{city} Serenity Wellness Stay", "city_centre", "mid", 2400, 4.2, ["garden", "wifi", "breakfast"]),
        ("{city} Ashram Lane Boutique", "city_centre", "mid", 2000, 4.1, ["wifi", "garden"]),
        ("{city} Pilgrim Comfort Hotel", "city_centre", "mid", 1800, 3.9, ["restaurant", "wifi", "parking"]),
        ("{city} Spiritual Hostel", "city_centre", "budget", 850, 3.4, ["wifi"]),
        ("{city} Old City Budget Lodge", "city_centre", "budget", 950, 3.2, ["wifi"]),
        ("{city} Highway Transit Inn", "near_airport", "budget", 1200, 3.5, ["wifi", "shuttle"]),
    ],
    "nature": [
        ("{city} Expedition Luxury Camp", "city_centre", "premium", 6500, 4.7, ["mountain_view", "spa", "restaurant", "wifi", "bonfire"]),
        ("{city} Alpine Panorama Resort", "city_centre", "premium", 5400, 4.5, ["mountain_view", "restaurant", "wifi", "breakfast"]),
        ("{city} Eco Valley Lodge", "city_centre", "mid", 3200, 4.3, ["mountain_view", "garden", "wifi", "breakfast"]),
        ("{city} Trailhead Boutique", "city_centre", "mid", 2800, 4.2, ["wifi", "bonfire", "restaurant"]),
        ("{city} Monastery View Inn", "city_centre", "mid", 2500, 4.0, ["mountain_view", "wifi"]),
        ("{city} Meadow Retreat", "city_centre", "mid", 2300, 3.9, ["garden", "wifi", "parking"]),
        ("{city} Trekker Base Hostel", "city_centre", "budget", 1000, 3.5, ["wifi", "bonfire"]),
        ("{city} Budget Basecamp Inn", "city_centre", "budget", 1150, 3.2, ["wifi"]),
        ("{city} Airport Acclimatize Stay", "near_airport", "budget", 1450, 3.6, ["wifi", "shuttle"]),
    ],
    "metro": [
        ("{city} Grand Metropolitan", "city_centre", "premium", 6800, 4.7, ["pool", "spa", "gym", "restaurant", "wifi"]),
        ("{city} Skyline Luxury Suites", "city_centre", "premium", 5900, 4.6, ["pool", "gym", "restaurant", "wifi"]),
        ("{city} Central Business Hotel", "city_centre", "mid", 3200, 4.2, ["gym", "restaurant", "wifi", "breakfast"]),
        ("{city} Downtown Boutique", "city_centre", "mid", 2900, 4.3, ["rooftop", "wifi", "breakfast"]),
        ("{city} Heritage Quarter Inn", "city_centre", "mid", 2600, 4.1, ["heritage_building", "wifi", "restaurant"]),
        ("{city} Airport Express Residency", "near_airport", "mid", 2400, 3.9, ["shuttle", "wifi", "restaurant"]),
        ("{city} Metro Budget Stay", "city_centre", "budget", 1200, 3.2, ["wifi"]),
        ("{city} Tech Park Lodge", "city_centre", "budget", 1350, 3.4, ["wifi", "parking"]),
        ("{city} Terminal Comfort Inn", "near_airport", "budget", 1500, 3.5, ["wifi", "shuttle"]),
    ],
}

# (title_tpl, category, base_price, duration_h, slot, rating, spots)
_ACTIVITY_POOL = [
    ("{city} Heritage & Old Town Walk", "culture", 500, 2.5, "morning", 4.5, 35),
    ("{city} Landmark Guided Tour", "culture", 650, 3.0, "morning", 4.6, 40),
    ("{city} Museum & Architecture Trail", "culture", 450, 2.0, "afternoon", 4.3, 45),
    ("{city} Evening Cultural Show", "culture", 700, 2.0, "evening", 4.4, 50),
    ("{city} Local Artisan & Craft Workshop", "culture", 800, 2.5, "afternoon", 4.4, 20),
    ("{city} Historical Monument Photo Walk", "culture", 350, 2.0, "morning", 4.2, 40),
    ("{city} Local Street Food Walk", "food", 600, 2.5, "evening", 4.7, 20),
    ("{city} Traditional Cooking Workshop", "food", 1100, 3.0, "afternoon", 4.5, 14),
    ("{city} Spice & Bazaar Tasting Tour", "food", 450, 2.0, "morning", 4.2, 25),
    ("{city} Regional Thali & Dessert Trail", "food", 750, 2.0, "evening", 4.6, 22),
    ("{city} Botanical & Park Stroll", "nature", 250, 2.0, "morning", 4.2, 60),
    ("{city} Scenic Viewpoint Sunset Excursion", "nature", 550, 2.5, "evening", 4.5, 40),
    ("{city} Full-Day Countryside & Valley Tour", "nature", 1600, 7.0, "full_day", 4.6, 20),
    ("{city} Guided Nature Trail", "nature", 700, 3.5, "morning", 4.4, 25),
    ("{city} Ayurveda & Wellness Session", "wellness", 1300, 2.0, "afternoon", 4.5, 16),
    ("{city} Sunrise Yoga & Meditation", "wellness", 400, 1.5, "morning", 4.6, 30),
    ("{city} Mountain Trek & Ridge Hike", "adventure", 1500, 5.0, "full_day", 4.6, 18),
    ("{city} Outdoor Zipline & Trail", "adventure", 1400, 3.0, "afternoon", 4.3, 20),
    ("{city} Sunset Beach & Shore Walk", "beach", 200, 1.5, "evening", 4.5, 60),
    ("{city} Coastal Snorkeling & Reef Trip", "water_sports", 2200, 3.5, "morning", 4.7, 15),
    ("{city} Kayaking & Paddleboard Session", "water_sports", 1000, 2.0, "morning", 4.4, 18),
]


def _build_stays_for_city(code: str, rng: random.Random) -> list[tuple]:
    """Return list of stay row tuples for a city (preserving legacy 8 cities)."""
    if code in STAY_DATA:
        rows = []
        for seq, (name, area, category, price, rating, amenities) in enumerate(STAY_DATA[code], 1):
            stay_id = generate_stay_id(code, seq)
            rooms_total = rng.randint(10, 50)
            rooms_left = rng.randint(3, rooms_total)
            rows.append((
                stay_id, code, name, area, category, price, rating,
                json.dumps(amenities), rooms_total, rooms_left,
            ))
        return rows

    info = CITY_CATALOG[code]
    city_name = info["name"]
    mult = info["price_multiplier"]
    templates = _STAY_TEMPLATES_BY_TYPE.get(info["type"], _STAY_TEMPLATES_BY_TYPE["metro"])
    rows = []
    for seq, (name_tpl, area, category, base_price, rating, amenities) in enumerate(templates, 1):
        stay_id = generate_stay_id(code, seq)
        price = max(600, round(int(base_price * mult) / 50) * 50)
        rooms_total = rng.randint(12, 45)
        rooms_left = rng.randint(4, rooms_total)
        rows.append((
            stay_id, code, name_tpl.format(city=city_name), area, category,
            price, rating, json.dumps(amenities), rooms_total, rooms_left,
        ))
    return rows


def _allowed_activity_categories(code: str) -> set[str]:
    info = CITY_CATALOG[code]
    flags = set(info["flags"])
    allowed = {"culture", "food"}
    if "nature" in flags or info["type"] in ("hill", "nature", "beach"):
        allowed.add("nature")
    if "wellness" in flags or info["type"] in ("spiritual", "hill", "heritage"):
        allowed.add("wellness")
    if "adventure" in flags or info["type"] in ("hill", "nature"):
        allowed.add("adventure")
    if "beach" in flags:
        allowed.add("beach")
    if "water_sports" in flags:
        allowed.add("water_sports")
    return allowed


def _build_activities_for_city(code: str, rng: random.Random) -> list[tuple]:
    """Return list of activity row tuples for a city (preserving legacy 8 cities)."""
    if code in ACTIVITY_DATA:
        rows = []
        for seq, (name, category, price, duration, slot, rating, spots) in enumerate(ACTIVITY_DATA[code], 1):
            act_id = generate_activity_id(code, seq)
            spots_left = rng.randint(3, spots)
            rows.append((
                act_id, code, name, category, price, duration, slot,
                '["mon","tue","wed","thu","fri","sat","sun"]',
                spots, spots_left, rating,
            ))
        return rows

    info = CITY_CATALOG[code]
    city_name = info["name"]
    mult = info["price_multiplier"]
    allowed = _allowed_activity_categories(code)
    eligible = [item for item in _ACTIVITY_POOL if item[1] in allowed]
    selected = eligible[:11]  # 10-12 activities per city

    rows = []
    for seq, (title_tpl, category, base_price, duration, slot, rating, spots) in enumerate(selected, 1):
        act_id = generate_activity_id(code, seq)
        price = max(100, round(int(base_price * mult) / 50) * 50)
        spots_left = rng.randint(4, spots)
        rows.append((
            act_id, code, title_tpl.format(city=city_name), category, price,
            duration, slot, '["mon","tue","wed","thu","fri","sat","sun"]',
            spots, spots_left, rating,
        ))
    return rows


def _ensure_schema_meta(cursor):
    """Create schema_meta table if missing (used for idempotent catalog/flight migrations)."""
    cursor.execute(
        "CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )


def _generate_flights_range(
    cursor,
    rng: random.Random,
    start_dt: date,
    end_dt: date,
    pairs: list[tuple[str, str]] | None = None,
    skip_route_dates: set[tuple[str, str, str]] | None = None,
) -> int:
    """Insert stratified 3-flight bundles (cheap, mid-day, premium) per route-day using executemany."""
    if pairs is None:
        city_codes = list(CITIES.keys())
        pairs = [(o, d) for o in city_codes for d in city_codes if o != d]

    num_days = (end_dt - start_dt).days + 1
    if num_days <= 0 or not pairs:
        return 0

    date_strs = [(start_dt + timedelta(days=i)).isoformat() for i in range(num_days)]
    flight_rows: list[tuple] = []
    skip = skip_route_dates or set()

    cheap_low, cheap_high = PRICE_TIERS["cheap"]
    prem_low, prem_high = PRICE_TIERS["premium"]
    cheap_span = (cheap_high - cheap_low) // 100 + 1
    prem_span = (prem_high - prem_low) // 100 + 1

    for origin, dest in pairs:
        multiplier = _distance_multiplier(origin, dest)
        for d_idx, d_str in enumerate(date_strs):
            if (origin, dest, d_str) in skip:
                continue

            h = _stable_route_date_hash(origin, dest, d_str)
            t_cheap = CHEAP_FLIGHT_TEMPLATES[h % len(CHEAP_FLIGHT_TEMPLATES)]
            t_mid = MIDDAY_FLIGHT_TEMPLATES[(h >> 8) % len(MIDDAY_FLIGHT_TEMPLATES)]
            t_prem = PREMIUM_FLIGHT_TEMPLATES[(h >> 16) % len(PREMIUM_FLIGHT_TEMPLATES)]

            mid_low, mid_high = PRICE_TIERS[t_mid[2]]
            mid_span = (mid_high - mid_low) // 100 + 1

            base_cheap = cheap_low + ((h >> 24) % cheap_span) * 100
            base_mid = mid_low + ((h >> 32) % mid_span) * 100
            base_prem = prem_low + ((h >> 40) % prem_span) * 100

            p_cheap = round(int(base_cheap * multiplier) / 100) * 100
            p_mid = round(int(base_mid * multiplier) / 100) * 100
            p_prem = round(int(base_prem * multiplier) / 100) * 100

            if p_mid <= p_cheap:
                p_mid = p_cheap + 200
            if p_prem <= p_mid:
                p_prem = p_mid + 300

            bundle = ((t_cheap, p_cheap), (t_mid, p_mid), (t_prem, p_prem))
            for seq, ((dep_time, offset, _tier, base_tags), price) in enumerate(bundle, 1):
                arrival = _calc_arrival(dep_time, offset + rng.randint(-10, 10))
                seats = rng.choice([40, 60, 80, 120, 150, 180])
                seats_left = (
                    rng.randint(0, seats)
                    if (d_idx > 0 and rng.random() < 0.08)
                    else rng.randint(5, seats)
                )
                flight_id = generate_flight_id(origin, dest, d_str, seq)
                airline = AIRLINES[(h >> (44 + seq * 3)) % len(AIRLINES)]
                flight_rows.append((
                    flight_id, origin, dest, d_str, dep_time, arrival,
                    airline, price, seats, seats_left, json.dumps(base_tags),
                ))

    cursor.executemany(
        "INSERT OR IGNORE INTO flights VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        flight_rows,
    )
    return len(flight_rows)


def seed_database():
    """Generate and insert all seed data. Deterministic and idempotent under atomic()."""
    from db import atomic

    rng = random.Random(SEED_RANDOM_SEED)
    start = seed_start_date()
    end = seed_end_date()

    with atomic() as cursor:
        _ensure_schema_meta(cursor)
        existing = cursor.execute("SELECT COUNT(*) as cnt FROM flights").fetchone()
        if existing and existing["cnt"] > 0:
            logger.info("Database already seeded; skipping.")
            return

        logger.info("Seeding database...")
        flight_count = _generate_flights_range(cursor, rng, start, end)
        logger.info(f"  Flights: {flight_count}")

        stay_rows = []
        activity_rows = []
        for code in CITIES:
            stay_rows.extend(_build_stays_for_city(code, rng))
            activity_rows.extend(_build_activities_for_city(code, rng))

        cursor.executemany(
            "INSERT INTO stays VALUES (?,?,?,?,?,?,?,?,?,?)",
            stay_rows,
        )
        cursor.executemany(
            "INSERT INTO activities VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            activity_rows,
        )
        cursor.execute(
            "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('flight_gen_version', ?)",
            (FLIGHT_GEN_VERSION,),
        )
        logger.info(f"  Stays: {len(stay_rows)}, Activities: {len(activity_rows)}")

    logger.info(f"Seed complete: {flight_count} flights, {len(stay_rows)} stays, {len(activity_rows)} activities")


def migrate_catalog_if_needed() -> dict:
    """Incrementally add missing cities/stays/activities and run one-time v2 flight migration.
    Never modifies existing trips, bookings, ledger entries, or booked flights.
    """
    from db import atomic

    today_ist = seed_start_date()
    target_end = seed_end_date()
    rng = random.Random(SEED_RANDOM_SEED + 2)

    added_stays = 0
    added_activities = 0
    added_flights = 0
    new_cities = set()
    flight_v2_migrated = False

    with atomic() as cursor:
        _ensure_schema_meta(cursor)
        existing_stay_cities = {
            r["city"] for r in cursor.execute("SELECT DISTINCT city FROM stays").fetchall()
        }
        existing_act_cities = {
            r["city"] for r in cursor.execute("SELECT DISTINCT city FROM activities").fetchall()
        }

        stay_rows = []
        for code in CITIES:
            if code not in existing_stay_cities:
                stay_rows.extend(_build_stays_for_city(code, rng))
                new_cities.add(code)
        if stay_rows:
            cursor.executemany("INSERT OR IGNORE INTO stays VALUES (?,?,?,?,?,?,?,?,?,?)", stay_rows)
            added_stays = len(stay_rows)

        act_rows = []
        for code in CITIES:
            if code not in existing_act_cities:
                act_rows.extend(_build_activities_for_city(code, rng))
                new_cities.add(code)
        if act_rows:
            cursor.executemany("INSERT OR IGNORE INTO activities VALUES (?,?,?,?,?,?,?,?,?,?,?)", act_rows)
            added_activities = len(act_rows)

        ver_row = cursor.execute(
            "SELECT value FROM schema_meta WHERE key = 'flight_gen_version'"
        ).fetchone()
        current_ver = ver_row["value"] if ver_row else None

        if current_ver != FLIGHT_GEN_VERSION:
            # One-time stratified flight upgrade: preserve any flight referenced by any booking
            booked_route_dates = {
                (r["origin"], r["destination"], r["date"])
                for r in cursor.execute(
                    "SELECT DISTINCT f.origin, f.destination, f.date "
                    "FROM flights f "
                    "JOIN bookings b ON b.item_id = f.id AND b.item_type = 'flight'"
                ).fetchall()
            }
            cursor.execute(
                "DELETE FROM flights "
                "WHERE id NOT IN (SELECT DISTINCT item_id FROM bookings WHERE item_type = 'flight')"
            )
            added_flights = _generate_flights_range(
                cursor, rng, today_ist, target_end, skip_route_dates=booked_route_dates
            )
            cursor.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('flight_gen_version', ?)",
                (FLIGHT_GEN_VERSION,),
            )
            flight_v2_migrated = True
        else:
            existing_pairs = {
                (r["origin"], r["destination"])
                for r in cursor.execute(
                    "SELECT DISTINCT origin, destination FROM flights WHERE date = ?",
                    (today_ist.isoformat(),),
                ).fetchall()
            }
            all_pairs = [(o, d) for o in CITIES for d in CITIES if o != d]
            missing_pairs = [p for p in all_pairs if p not in existing_pairs]
            if missing_pairs:
                added_flights = _generate_flights_range(cursor, rng, today_ist, target_end, pairs=missing_pairs)

    if added_stays or added_activities or added_flights or flight_v2_migrated:
        logger.info(
            f"Catalog migration: cities={len(new_cities)}, stays={added_stays}, "
            f"activities={added_activities}, flights={added_flights}, v2={flight_v2_migrated}."
        )
    return {
        "cities_added": len(new_cities),
        "stays": added_stays,
        "activities": added_activities,
        "flights": added_flights,
        "flight_v2_migrated": flight_v2_migrated,
    }


def extend_flight_window_if_needed(min_days_ahead: int = 45) -> int:
    """Extend flight seed window up to today+90d if fewer than `min_days_ahead` days remain.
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
