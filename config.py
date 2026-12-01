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
CITIES = {
    "BOM": "Mumbai",
    "DEL": "Delhi",
    "BLR": "Bengaluru",
    "GOI": "Goa",
    "JAI": "Jaipur",
    "COK": "Kochi",
    "UDR": "Udaipur",
    "MNL": "Manali",
}

# Reverse lookup: name -> code (case-insensitive)
CITY_NAME_TO_CODE = {name.lower(): code for code, name in CITIES.items()}
# Also allow code lookups
CITY_NAME_TO_CODE.update({code.lower(): code for code in CITIES})
# Common aliases judges/users type
CITY_NAME_TO_CODE.update({
    "bombay": "BOM",
    "bangalore": "BLR",
    "panaji": "GOI",
    "panjim": "GOI",
    "north goa": "GOI",
    "south goa": "GOI",
    "cochin": "COK",
    "ernakulam": "COK",
    "new delhi": "DEL",
})

# ── Seed Data ───────────────────────────────────────────────────────
SEED_RANDOM_SEED = 42
SEED_DAYS_AHEAD = 120  # generate flights for 120 days from deploy date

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

# ── Activity Slots ──────────────────────────────────────────────────
ACTIVITY_SLOTS = ["morning", "afternoon", "evening", "full_day"]

# ── Activity Categories ─────────────────────────────────────────────
ACTIVITY_CATEGORIES = ["beach", "water_sports", "culture", "food", "nature", "adventure", "wellness"]
