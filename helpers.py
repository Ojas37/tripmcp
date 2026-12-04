"""
Shared utility functions — formatting, ID generation, date helpers.
"""

import difflib
import math
import re
from datetime import date, datetime, timedelta
from typing import Optional

from config import (
    CITIES, CITY_CATALOG, CITY_NAME_TO_CODE, REGION_SUGGESTIONS,
    seed_start_date, seed_end_date,
)


# ── Indian Digit Formatting ─────────────────────────────────────────

def format_inr(amount: int) -> str:
    """Format an integer rupee amount with Indian digit grouping.

    Examples:
        format_inr(1234)     → '₹1,234'
        format_inr(123456)   → '₹1,23,456'
        format_inr(1234567)  → '₹12,34,567'
        format_inr(0)        → '₹0'
        format_inr(-5000)    → '-₹5,000'
    """
    if amount < 0:
        return f"-{format_inr(-amount)}"

    s = str(amount)
    if len(s) <= 3:
        return f"₹{s}"

    # Last 3 digits, then groups of 2
    last3 = s[-3:]
    rest = s[:-3]
    groups = []
    while rest:
        groups.append(rest[-2:])
        rest = rest[:-2]
    groups.reverse()
    return f"₹{','.join(groups)},{last3}"


# ── City Helpers ─────────────────────────────────────────────────────

_INFERRED_PLACE_TYPES = {
    "bali": "beach", "phuket": "beach", "maldives": "beach", "mauritius": "beach",
    "krabi": "beach", "langkawi": "beach", "pondicherry": "beach", "puducherry": "beach",
    "kovalam": "beach", "varkala": "beach", "gokarna": "beach", "alibaug": "beach",
    "lakshadweep": "beach", "diu": "beach", "puri": "beach",
    "kasol": "hill", "mussoorie": "hill", "nainital": "hill", "gangtok": "hill",
    "shillong": "hill", "coorg": "hill", "kodagu": "hill", "kodaikanal": "hill",
    "lonavala": "hill", "mahabaleshwar": "hill", "mount abu": "hill", "srinagar": "hill",
    "kashmir": "hill", "gulmarg": "hill", "auli": "hill", "spiti": "hill",
    "paris": "heritage", "rome": "heritage", "cairo": "heritage", "hampi": "heritage",
    "jodhpur": "heritage", "jaisalmer": "heritage", "bikaner": "heritage", "khajuraho": "heritage",
    "madurai": "heritage", "thanjavur": "heritage", "aurangabad": "heritage",
    "london": "metro", "dubai": "metro", "singapore": "metro", "tokyo": "metro",
    "bangkok": "metro", "new york": "metro", "chandigarh": "metro", "lucknow": "metro",
    "haridwar": "spiritual", "tirupati": "spiritual", "shirdi": "spiritual",
    "bodh gaya": "spiritual", "mathura": "spiritual", "dwarka": "spiritual",
    "jim corbett": "nature", "kaziranga": "nature", "ranthambore": "nature", "wayanad": "nature",
}

_TYPE_DISPLAY_ORDER = ["beach", "hill", "heritage", "spiritual", "nature", "metro"]


def grouped_supported_cities_text() -> str:
    """Return all supported cities grouped by type as a concise plain string."""
    by_type: dict[str, list[str]] = {}
    for info in CITY_CATALOG.values():
        by_type.setdefault(info["type"], []).append(info["name"])
    parts = []
    for t in _TYPE_DISPLAY_ORDER:
        if t in by_type:
            parts.append(f"{t.title()}: {', '.join(by_type[t])}")
    return " | ".join(parts)


def resolve_city_with_info(name_or_code: str) -> tuple[Optional[str], str, Optional[str]]:
    """Resolve a city name, code, alias, or close spelling using difflib.

    Returns:
        (code, match_kind, note) where match_kind is 'exact', 'fuzzy', 'region', or 'none'.
    """
    raw = (name_or_code or "").strip()
    key = raw.lower()
    if not key:
        return None, "none", None

    if key in CITY_NAME_TO_CODE:
        return CITY_NAME_TO_CODE[key], "exact", None

    if key in REGION_SUGGESTIONS:
        codes = REGION_SUGGESTIONS[key]
        names = " or ".join(CITY_CATALOG[c]["name"] for c in codes)
        return None, "region", f"'{raw}' is a region, not a city — try {names}."

    # Fuzzy match against known city names and aliases (exclude 3-letter codes to avoid false positives)
    candidates = [k for k in CITY_NAME_TO_CODE.keys() if len(k) > 3]
    matches = difflib.get_close_matches(key, candidates, n=1, cutoff=0.75)
    if matches:
        code = CITY_NAME_TO_CODE[matches[0]]
        canonical = CITY_CATALOG[code]["name"]
        return code, "fuzzy", f"Matched '{raw}' to {canonical} ({code})."

    return None, "none", None


def format_unsupported_destination_error(place: str) -> tuple[str, str]:
    """Build a helpful UNSUPPORTED_ROUTE (message, next_hint) for an unknown city or region."""
    raw = (place or "").strip()
    key = raw.lower()
    grouped = grouped_supported_cities_text()

    if key in REGION_SUGGESTIONS:
        codes = REGION_SUGGESTIONS[key]
        names = " or ".join(CITY_CATALOG[c]["name"] for c in codes)
        msg = (
            f"'{raw}' is a region, not a city — try {names}. "
            f"All supported cities — {grouped}."
        )
        hint = f"Offer {names} (or another city from the grouped list) to the user and ask which city they prefer."
        return msg, hint

    inferred_type = _INFERRED_PLACE_TYPES.get(key)
    if not inferred_type:
        for kw, t in (
            ("beach", "beach"), ("island", "beach"), ("hill", "hill"),
            ("mountain", "hill"), ("temple", "spiritual"), ("fort", "heritage"),
        ):
            if kw in key:
                inferred_type = t
                break

    if inferred_type:
        alts = [info["name"] for info in CITY_CATALOG.values() if info["type"] == inferred_type][:6]
        alt_str = ", ".join(alts)
        msg = (
            f"'{raw}' is not supported. Closest {inferred_type} alternatives: {alt_str}. "
            f"All supported cities — {grouped}."
        )
        hint = f"Offer the {inferred_type} alternatives ({alt_str}) or any supported city to the user."
        return msg, hint

    msg = f"'{raw}' is not a supported destination. Supported cities — {grouped}."
    hint = "Offer the grouped list of supported Indian cities to the user and ask which city they want."
    return msg, hint


def resolve_city(name_or_code: str) -> Optional[str]:
    """Resolve a city name, code, alias, or close spelling to its 3-letter code."""
    code, _, _ = resolve_city_with_info(name_or_code)
    return code


def city_display(code: str) -> str:
    """Return 'City Name (CODE)' for display."""
    name = CITIES.get(code, code)
    return f"{name} ({code})"


# ── ID Generation ────────────────────────────────────────────────────

_counters: dict[str, int] = {}

def reset_id_counters():
    """Reset all ID counters (for testing)."""
    _counters.clear()


def _next_counter(prefix: str) -> int:
    """Get the next sequential number for a prefix."""
    _counters[prefix] = _counters.get(prefix, 0) + 1
    return _counters[prefix]


def generate_trip_id(cursor=None) -> str:
    """Generate a unique trip ID like TR-0001, safe across restarts and threads."""
    if cursor is not None:
        row = cursor.execute("SELECT COALESCE(MAX(CAST(SUBSTR(id, 4) AS INTEGER)), 0) AS m FROM trips").fetchone()
    else:
        from db import query_one
        row = query_one("SELECT COALESCE(MAX(CAST(SUBSTR(id, 4) AS INTEGER)), 0) AS m FROM trips")
    db_max = row["m"] if row else 0
    next_val = max(db_max, _counters.get("TR", 0)) + 1
    _counters["TR"] = next_val
    return f"TR-{next_val:04d}"


def generate_booking_id(cursor=None) -> str:
    """Generate a unique booking ID like BK-0001, safe across restarts and threads."""
    if cursor is not None:
        row = cursor.execute("SELECT COALESCE(MAX(CAST(SUBSTR(id, 4) AS INTEGER)), 0) AS m FROM bookings").fetchone()
    else:
        from db import query_one
        row = query_one("SELECT COALESCE(MAX(CAST(SUBSTR(id, 4) AS INTEGER)), 0) AS m FROM bookings")
    db_max = row["m"] if row else 0
    next_val = max(db_max, _counters.get("BK", 0)) + 1
    _counters["BK"] = next_val
    return f"BK-{next_val:04d}"


def generate_flight_id(origin: str, dest: str, date_str: str, seq: int) -> str:
    """Generate a flight ID like FL-BOM-GOI-20261220-03."""
    d = date_str.replace("-", "")
    return f"FL-{origin}-{dest}-{d}-{seq:02d}"


def generate_stay_id(city: str, seq: int) -> str:
    """Generate a stay ID like ST-GOI-007."""
    return f"ST-{city}-{seq:03d}"


def generate_activity_id(city: str, seq: int) -> str:
    """Generate an activity ID like AC-GOI-012."""
    return f"AC-{city}-{seq:03d}"


# ── Date Helpers ─────────────────────────────────────────────────────

def parse_date(date_str: str) -> date:
    """Parse YYYY-MM-DD string to date. Raises ValueError on bad format."""
    return datetime.strptime(date_str, "%Y-%m-%d").date()


def validate_date_range(start_str: str, end_str: str) -> tuple[date, date]:
    """Validate and parse a date range. Returns (start, end).
    Allows start == end for same-day / one-way trips. Raises ValueError if start > end.
    """
    start = parse_date(start_str)
    end = parse_date(end_str)
    if start > end:
        raise ValueError(f"Start date {start_str} must not be after end date {end_str}")
    return start, end


def validate_date_in_seed_range(date_str: str) -> date:
    """Validate a date is within the seed data range.
    Raises ValueError if out of range.
    """
    d = parse_date(date_str)
    start = seed_start_date()
    end = seed_end_date()
    if d < start or d > end:
        raise ValueError(
            f"Date {date_str} is outside the available range "
            f"({start.isoformat()} to {end.isoformat()})"
        )
    return d


def date_range(start: date, end: date) -> list[date]:
    """Return list of dates from start (inclusive) to end (exclusive)."""
    days = []
    current = start
    while current < end:
        days.append(current)
        current += timedelta(days=1)
    return days


def nights_between(check_in: str, check_out: str) -> int:
    """Calculate number of nights between check-in and check-out."""
    ci = parse_date(check_in)
    co = parse_date(check_out)
    return (co - ci).days


def rooms_needed(traveller_count: int) -> int:
    """Calculate rooms needed: one room per two guests, rounded up."""
    return math.ceil(traveller_count / 2)


# ── Item Type Detection ──────────────────────────────────────────────

def detect_item_type(item_id: str) -> Optional[str]:
    """Detect item type from ID prefix. Returns 'flight', 'stay', 'activity', or None."""
    if item_id.startswith("FL-"):
        return "flight"
    elif item_id.startswith("ST-"):
        return "stay"
    elif item_id.startswith("AC-"):
        return "activity"
    return None
