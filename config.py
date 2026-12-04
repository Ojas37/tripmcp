"""
TripPilot configuration — single source of truth for all constants.
"""

import os
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))

# ── Database ────────────────────────────────────────────────────────
DB_PATH = os.getenv("DB_PATH", "trippilot.db")

# ── Server ──────────────────────────────────────────────────────────
HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8000"))
LOG_LEVEL = os.getenv("LOG_LEVEL", "info")
PUBLIC_DOMAIN = os.getenv("PUBLIC_DOMAIN", "")
AUTO_RESET_ON_BOOT = os.getenv("AUTO_RESET_ON_BOOT", "false").strip().lower() in ("1", "true", "yes")

# ── Supported Cities ────────────────────────────────────────────────
PRICE_TIER_MULTIPLIERS = {
    "budget": 0.85,
    "mid": 1.00,
    "premium": 1.25,
}

CITY_CATALOG = {
    "BOM": {
        "code": "BOM",
        "name": "Mumbai",
        "aliases": ["bombay", "navi mumbai", "juhu", "colaba", "bandra"],
        "type": "metro",
        "price_tier": "premium",
        "price_multiplier": 1.25,
        "flags": ["food", "culture", "nightlife", "beach"],
        "description": "Financial capital with coastal promenades, heritage, and street food.",
        "lat": 19.0760,
        "lon": 72.8777,
    },
    "DEL": {
        "code": "DEL",
        "name": "Delhi",
        "aliases": ["new delhi", "ncr", "old delhi"],
        "type": "metro",
        "price_tier": "mid",
        "price_multiplier": 1.00,
        "flags": ["culture", "food", "nightlife", "nature"],
        "description": "Historic capital blending Mughal monuments, markets, and street food.",
        "lat": 28.6139,
        "lon": 77.2090,
    },
    "BLR": {
        "code": "BLR",
        "name": "Bengaluru",
        "aliases": ["bangalore", "bengalooru", "garden city"],
        "type": "metro",
        "price_tier": "mid",
        "price_multiplier": 1.00,
        "flags": ["food", "nightlife", "nature", "culture"],
        "description": "Tree-lined tech hub known for parks, cafes, and craft breweries.",
        "lat": 12.9716,
        "lon": 77.5946,
    },
    "GOI": {
        "code": "GOI",
        "name": "Goa",
        "aliases": ["panaji", "panjim", "north goa", "south goa", "calangute", "baga", "dabolim"],
        "type": "beach",
        "price_tier": "mid",
        "price_multiplier": 1.00,
        "flags": ["beach", "water_sports", "nightlife", "food", "culture"],
        "description": "Sun-soaked beaches, water sports, Portuguese heritage, and seafood.",
        "lat": 15.2993,
        "lon": 74.1240,
    },
    "JAI": {
        "code": "JAI",
        "name": "Jaipur",
        "aliases": ["pink city", "amer"],
        "type": "heritage",
        "price_tier": "mid",
        "price_multiplier": 1.00,
        "flags": ["culture", "food", "adventure"],
        "description": "The Pink City of royal forts, palaces, and colourful bazaars.",
        "lat": 26.9124,
        "lon": 75.7873,
    },
    "COK": {
        "code": "COK",
        "name": "Kochi",
        "aliases": ["cochin", "ernakulam", "fort kochi"],
        "type": "beach",
        "price_tier": "mid",
        "price_multiplier": 1.00,
        "flags": ["culture", "beach", "nature", "food"],
        "description": "Coastal port with Chinese fishing nets, backwaters, and spice markets.",
        "lat": 9.9312,
        "lon": 76.2673,
    },
    "UDR": {
        "code": "UDR",
        "name": "Udaipur",
        "aliases": ["city of lakes", "mewar"],
        "type": "heritage",
        "price_tier": "premium",
        "price_multiplier": 1.25,
        "flags": ["culture", "nature", "food", "wellness"],
        "description": "City of Lakes featuring lakeside palaces and romantic sunset views.",
        "lat": 24.5854,
        "lon": 73.7125,
    },
    "MNL": {
        "code": "MNL",
        "name": "Manali",
        "aliases": ["kullu manali", "solang", "old manali"],
        "type": "hill",
        "price_tier": "budget",
        "price_multiplier": 0.85,
        "flags": ["nature", "adventure", "wellness", "culture"],
        "description": "Himalayan valley town for mountain passes, treks, and river rafting.",
        "lat": 32.2432,
        "lon": 77.1892,
    },
    "AGR": {
        "code": "AGR",
        "name": "Agra",
        "aliases": ["taj city", "taj mahal"],
        "type": "heritage",
        "price_tier": "budget",
        "price_multiplier": 0.85,
        "flags": ["culture", "food"],
        "description": "Home to the Taj Mahal, Agra Fort, and Mughal-era architecture.",
        "lat": 27.1767,
        "lon": 78.0081,
    },
    "VNS": {
        "code": "VNS",
        "name": "Varanasi",
        "aliases": ["banaras", "benares", "kashi"],
        "type": "spiritual",
        "price_tier": "budget",
        "price_multiplier": 0.85,
        "flags": ["culture", "food", "wellness"],
        "description": "Ancient riverfront spiritual city on the Ganges ghats.",
        "lat": 25.3176,
        "lon": 82.9739,
    },
    "RSH": {
        "code": "RSH",
        "name": "Rishikesh",
        "aliases": ["dehradun", "laxman jhula", "tapovan"],
        "type": "spiritual",
        "price_tier": "budget",
        "price_multiplier": 0.85,
        "flags": ["wellness", "adventure", "nature", "culture"],
        "description": "Yoga capital on the Ganga offering ashrams, rafting, and Himalayan foothills.",
        "lat": 30.0869,
        "lon": 78.2676,
    },
    "SML": {
        "code": "SML",
        "name": "Shimla",
        "aliases": ["simla", "kufri", "mall road shimla"],
        "type": "hill",
        "price_tier": "mid",
        "price_multiplier": 1.00,
        "flags": ["nature", "culture", "wellness"],
        "description": "Colonial-era hill station with pine ridges and toy-train heritage.",
        "lat": 31.1048,
        "lon": 77.1734,
    },
    "LEH": {
        "code": "LEH",
        "name": "Leh",
        "aliases": ["leh city", "pangong", "nubra"],
        "type": "nature",
        "price_tier": "premium",
        "price_multiplier": 1.25,
        "flags": ["adventure", "nature", "culture"],
        "description": "High-altitude desert town of monasteries, mountain passes, and turquoise lakes.",
        "lat": 34.1526,
        "lon": 77.5771,
    },
    "DJL": {
        "code": "DJL",
        "name": "Darjeeling",
        "aliases": ["bagdogra", "queen of hills", "kalimpong"],
        "type": "hill",
        "price_tier": "mid",
        "price_multiplier": 1.00,
        "flags": ["nature", "culture", "food"],
        "description": "Tea-garden hill station with Kanchenjunga sunrises and toy train.",
        "lat": 27.0410,
        "lon": 88.2663,
    },
    "IXZ": {
        "code": "IXZ",
        "name": "Port Blair",
        "aliases": ["havelock", "swaraj dweep", "neil island", "portblair"],
        "type": "beach",
        "price_tier": "premium",
        "price_multiplier": 1.25,
        "flags": ["beach", "water_sports", "nature", "adventure"],
        "description": "Island gateway to coral reefs, turquoise lagoons, and Cellular Jail.",
        "lat": 11.6234,
        "lon": 92.7265,
    },
    "MNR": {
        "code": "MNR",
        "name": "Munnar",
        "aliases": ["devikulam", "idukki"],
        "type": "hill",
        "price_tier": "mid",
        "price_multiplier": 1.00,
        "flags": ["nature", "wellness", "food"],
        "description": "Misty Western Ghats hill station carpeted with tea plantations.",
        "lat": 10.0889,
        "lon": 77.0595,
    },
    "OTY": {
        "code": "OTY",
        "name": "Ooty",
        "aliases": ["udhagamandalam", "ootacamund", "coonoor", "nilgiris"],
        "type": "hill",
        "price_tier": "mid",
        "price_multiplier": 1.00,
        "flags": ["nature", "culture", "food"],
        "description": "Nilgiri hill retreat with botanical gardens, lakes, and tea estates.",
        "lat": 11.4102,
        "lon": 76.6950,
    },
    "MYQ": {
        "code": "MYQ",
        "name": "Mysuru",
        "aliases": ["mysore", "palace city"],
        "type": "heritage",
        "price_tier": "budget",
        "price_multiplier": 0.85,
        "flags": ["culture", "food", "wellness", "nature"],
        "description": "Royal heritage city famed for Mysore Palace, silk, and yoga.",
        "lat": 12.2958,
        "lon": 76.6394,
    },
    "HYD": {
        "code": "HYD",
        "name": "Hyderabad",
        "aliases": ["cyberabad", "secunderabad", "charminar"],
        "type": "metro",
        "price_tier": "mid",
        "price_multiplier": 1.00,
        "flags": ["food", "culture", "nightlife"],
        "description": "City of Pearls blending Charminar heritage, biryani, and tech hubs.",
        "lat": 17.3850,
        "lon": 78.4867,
    },
    "MAA": {
        "code": "MAA",
        "name": "Chennai",
        "aliases": ["madras", "marina beach", "mylapore"],
        "type": "metro",
        "price_tier": "mid",
        "price_multiplier": 1.00,
        "flags": ["beach", "culture", "food"],
        "description": "Coastal South Indian metropolis of temples, Marina Beach, and filter coffee.",
        "lat": 13.0827,
        "lon": 80.2707,
    },
    "CCU": {
        "code": "CCU",
        "name": "Kolkata",
        "aliases": ["calcutta", "city of joy"],
        "type": "metro",
        "price_tier": "budget",
        "price_multiplier": 0.85,
        "flags": ["culture", "food", "nightlife"],
        "description": "Cultural capital known for colonial architecture, sweets, and tramways.",
        "lat": 22.5726,
        "lon": 88.3639,
    },
    "PNQ": {
        "code": "PNQ",
        "name": "Pune",
        "aliases": ["poona", "koregaon park"],
        "type": "metro",
        "price_tier": "mid",
        "price_multiplier": 1.00,
        "flags": ["food", "culture", "nightlife", "nature"],
        "description": "Vibrant university and tech city surrounded by Sahyadri hill forts.",
        "lat": 18.5204,
        "lon": 73.8567,
    },
    "AMD": {
        "code": "AMD",
        "name": "Ahmedabad",
        "aliases": ["amdavad", "sabarmati"],
        "type": "heritage",
        "price_tier": "budget",
        "price_multiplier": 0.85,
        "flags": ["culture", "food"],
        "description": "UNESCO World Heritage city of stepwells, pols, and Gujarati cuisine.",
        "lat": 23.0225,
        "lon": 72.5714,
    },
    "ATQ": {
        "code": "ATQ",
        "name": "Amritsar",
        "aliases": ["golden temple", "ambarsar"],
        "type": "spiritual",
        "price_tier": "budget",
        "price_multiplier": 0.85,
        "flags": ["culture", "food", "wellness"],
        "description": "Spiritual home of the Golden Temple and legendary Punjabi cuisine.",
        "lat": 31.6340,
        "lon": 74.8723,
    },
}

CITIES = {code: info["name"] for code, info in CITY_CATALOG.items()}

CITY_NAME_TO_CODE = {}
for _code, _info in CITY_CATALOG.items():
    CITY_NAME_TO_CODE[_info["name"].lower()] = _code
    CITY_NAME_TO_CODE[_code.lower()] = _code
    for _alias in _info["aliases"]:
        CITY_NAME_TO_CODE[_alias.lower()] = _code

REGION_SUGGESTIONS = {
    "kerala": ["COK", "MNR"],
    "himachal": ["SML", "MNL"],
    "himachal pradesh": ["SML", "MNL"],
    "ladakh": ["LEH"],
    "leh ladakh": ["LEH"],
    "andaman": ["IXZ"],
    "andamans": ["IXZ"],
    "andaman and nicobar": ["IXZ"],
    "andaman & nicobar": ["IXZ"],
    "rajasthan": ["JAI", "UDR"],
}

# ── Seed Data ───────────────────────────────────────────────────────
SEED_RANDOM_SEED = 42
SEED_DAYS_AHEAD = 90  # generate flights for 90 days from deploy date

def seed_start_date() -> date:
    """First date for which seed data is generated (IST)."""
    return datetime.now(IST).date()


def seed_end_date() -> date:
    """Last date for which seed data is generated (IST)."""
    return seed_start_date() + timedelta(days=SEED_DAYS_AHEAD)

# ── Airlines ────────────────────────────────────────────────────────
AIRLINES = ["IndiGo", "Air India", "SpiceJet", "Vistara", "AirAsia India", "GoFirst"]

# ── Pricing Policy ──────────────────────────────────────────────────
# Cancellation refund rates (fraction of price refunded)
REFUND_RATE = {
    "flight": 0.80,    # 80% refund
    "stay": 0.90,      # 90% refund
    "activity": 1.00,  # 100% refund
}

# Change fees
FLIGHT_CHANGE_FEE_PER_TRAVELLER = 500  # ₹500 flat per traveller
STAY_CHANGE_FEE = 0                     # No fee, only price difference
ACTIVITY_CHANGE_FEE = 0                 # No fee

# Stay room rule
GUESTS_PER_ROOM = 2  # one room per two guests

# ── Budget Split Guidance ───────────────────────────────────────────
BUDGET_SPLIT = {
    "flights": 0.35,
    "stays": 0.40,
    "activities": 0.15,
    "buffer": 0.10,
}

# ── Scoring Weights (per item type) ────────────────────────────────
SCORING_WEIGHTS = {
    "flight": {"price": 0.40, "preference": 0.35, "convenience": 0.25},
    "stay":   {"price": 0.35, "preference": 0.25, "rating": 0.25, "convenience": 0.15},
    "activity": {"price": 0.25, "preference": 0.40, "rating": 0.20, "convenience": 0.15},
}

# ── Preference Keywords ────────────────────────────────────────────
# Maps preference keywords to item attributes for matching
EARLY_FLIGHT_CUTOFF = "08:00"  # flights departing before this are "early"

# ── Error Codes ─────────────────────────────────────────────────────
class ErrorCode:
    NOT_FOUND = "NOT_FOUND"
    SOLD_OUT = "SOLD_OUT"
    OVER_BUDGET = "OVER_BUDGET"
    ALREADY_CANCELLED = "ALREADY_CANCELLED"
    ALREADY_ACTIVE = "ALREADY_ACTIVE"
    INVALID_DATE = "INVALID_DATE"
    UNSUPPORTED_ROUTE = "UNSUPPORTED_ROUTE"
    CONFLICT = "CONFLICT"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    RATE_LIMITED = "RATE_LIMITED"
    EMAIL_FAILED = "EMAIL_FAILED"


# ── Optional Email Confirmation Config ──────────────────────────────
def get_email_config() -> dict:
    """Read email settings dynamically from environment variables."""
    def _int_env(name: str, default: int) -> int:
        try:
            return max(1, int(os.getenv(name, str(default))))
        except ValueError:
            return default

    try:
        timeout = max(0.5, float(os.getenv("EMAIL_TIMEOUT_SECONDS", "4")))
    except ValueError:
        timeout = 4.0

    return {
        "enabled": os.getenv("EMAIL_ENABLED", "false").strip().lower() in ("1", "true", "yes"),
        "provider": os.getenv("EMAIL_PROVIDER", "resend").strip().lower() or "resend",
        "api_key": os.getenv("EMAIL_API_KEY", "").strip(),
        "from_addr": os.getenv("EMAIL_FROM", "").strip(),
        "timeout_seconds": timeout,
        "max_per_trip": _int_env("EMAIL_MAX_PER_TRIP", 5),
        "max_per_recipient_24h": _int_env("EMAIL_MAX_PER_RECIPIENT_24H", 3),
        "max_global_per_hour": _int_env("EMAIL_MAX_GLOBAL_PER_HOUR", 60),
        "duplicate_window_seconds": _int_env("EMAIL_DUPLICATE_WINDOW_SECONDS", 600),
    }

# ── Activity Slots ──────────────────────────────────────────────────
ACTIVITY_SLOTS = ["morning", "afternoon", "evening", "full_day"]

# ── Activity Categories ─────────────────────────────────────────────
ACTIVITY_CATEGORIES = ["beach", "water_sports", "culture", "food", "nature", "adventure", "wellness"]
