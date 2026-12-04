"""
Shared utility functions — formatting, ID generation, date helpers.
"""

import math
import re
from datetime import date, datetime, timedelta
from typing import Optional

from config import CITIES, CITY_NAME_TO_CODE, seed_start_date, seed_end_date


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

def resolve_city(name_or_code: str) -> Optional[str]:
    """Resolve a city name or code to its standard 3-letter code.
    Returns None if not found.
    """
    key = name_or_code.strip().lower()
    return CITY_NAME_TO_CODE.get(key)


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
