"""
Trip service — create, read, update, delete trips.
"""

import json
import logging
from datetime import datetime
from typing import Optional

from config import ErrorCode, BUDGET_SPLIT, CITIES
from db import atomic, query_one, query
from helpers import (
    generate_trip_id, resolve_city, city_display,
    validate_date_range, validate_date_in_seed_range, format_inr,
)
from models import BudgetInfo

logger = logging.getLogger("trippilot.trip")


class TripError(Exception):
    def __init__(self, error_code: str, message: str, next_hint: str = ""):
        self.error_code = error_code
        self.message = message
        self.next_hint = next_hint
        super().__init__(message)


def create_trip(
    origin: str,
    destination: str,
    start_date: str,
    end_date: str,
    budget: int,
    traveller_count: int = 1,
    likes: Optional[list] = None,
    dislikes: Optional[list] = None,
) -> dict:
    """Create a new trip. Returns the trip dict."""
    if not origin or len(origin) > 200 or not destination or len(destination) > 200:
        raise TripError(ErrorCode.VALIDATION_ERROR, "City names must be between 1 and 200 characters.")
    for kw in (likes or []) + (dislikes or []):
        if len(str(kw)) > 200:
            raise TripError(ErrorCode.VALIDATION_ERROR, "Preference keywords must be 200 characters or fewer.")

    # Validate cities
    origin_code = resolve_city(origin)
    if not origin_code:
        supported = ", ".join(CITIES.values())
        raise TripError(
            ErrorCode.UNSUPPORTED_ROUTE,
            f"'{origin}' is not a supported city. Supported cities: {supported}."
        )

    dest_code = resolve_city(destination)
    if not dest_code:
        supported = ", ".join(CITIES.values())
        raise TripError(
            ErrorCode.UNSUPPORTED_ROUTE,
            f"'{destination}' is not a supported city. Supported cities: {supported}."
        )

    if origin_code == dest_code:
        raise TripError(ErrorCode.VALIDATION_ERROR, "Origin and destination must be different cities.")

    # Validate dates
    try:
        start, end = validate_date_range(start_date, end_date)
        validate_date_in_seed_range(start_date)
        validate_date_in_seed_range(end_date)
    except ValueError as e:
        raise TripError(ErrorCode.INVALID_DATE, str(e))

    # Validate budget
    if budget <= 0:
        raise TripError(ErrorCode.VALIDATION_ERROR, "Budget must be a positive number of rupees.")
    if traveller_count <= 0:
        raise TripError(ErrorCode.VALIDATION_ERROR, "Traveller count must be at least 1.")

    # Build preferences
    prefs = {"likes": likes or [], "dislikes": dislikes or []}

    now = datetime.utcnow().isoformat()

    with atomic() as cur:
        trip_id = generate_trip_id(cur)
        cur.execute(
            "INSERT INTO trips VALUES (?,?,?,?,?,?,?,?,?)",
            (trip_id, origin_code, dest_code, start_date, end_date,
             budget, traveller_count, json.dumps(prefs), now),
        )

    # Suggested budget split (guidance only)
    split = {
        k: int(budget * v) for k, v in BUDGET_SPLIT.items()
    }

    return {
        "trip_id": trip_id,
        "origin": city_display(origin_code),
        "destination": city_display(dest_code),
        "start_date": start_date,
        "end_date": end_date,
        "traveller_count": traveller_count,
        "preferences": prefs,
        "suggested_budget_split": {
            "flights": format_inr(split["flights"]),
            "stays": format_inr(split["stays"]),
            "activities": format_inr(split["activities"]),
            "buffer": format_inr(split["buffer"]),
        },
    }


def get_trip(trip_id: str) -> dict:
    """Get a trip by ID. Raises TripError if not found."""
    row = query_one("SELECT * FROM trips WHERE id = ?", (trip_id,))
    if row is None:
        raise TripError(
            ErrorCode.NOT_FOUND,
            f"Trip '{trip_id}' not found.",
            next_hint="Call create_trip first to start a trip and get a valid trip_id.",
        )
    return _row_to_dict(row)


def update_trip(
    trip_id: str,
    budget: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    likes: Optional[list] = None,
    dislikes: Optional[list] = None,
) -> dict:
    """Update trip fields. Returns updated trip dict."""
    trip = get_trip(trip_id)  # raises if not found

    updates = {}
    warnings = []

    if budget is not None:
        if budget <= 0:
            raise TripError(ErrorCode.VALIDATION_ERROR, "Budget must be positive.")
        updates["budget"] = budget

    if start_date is not None or end_date is not None:
        new_start = start_date or trip["start_date"]
        new_end = end_date or trip["end_date"]
        try:
            validate_date_range(new_start, new_end)
            validate_date_in_seed_range(new_start)
            validate_date_in_seed_range(new_end)
        except ValueError as e:
            raise TripError(ErrorCode.INVALID_DATE, str(e))
        if start_date:
            updates["start_date"] = start_date
        if end_date:
            updates["end_date"] = end_date

    prefs = trip["preferences"]
    if likes is not None:
        prefs["likes"] = likes
    if dislikes is not None:
        prefs["dislikes"] = dislikes
    if likes is not None or dislikes is not None:
        updates["preferences"] = json.dumps(prefs)

    if updates:
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        values = list(updates.values()) + [trip_id]
        with atomic() as cur:
            cur.execute(f"UPDATE trips SET {set_clause} WHERE id = ?", values)

    # Check if new budget is below current spending (warning, not rejection)
    if budget is not None:
        from services.ledger import get_budget
        b = get_budget(trip_id)
        if b and b.spent > budget:
            warnings.append(
                f"New budget {format_inr(budget)} is below current spending {format_inr(b.spent)}. "
                f"Trip is now over budget by {format_inr(b.spent - budget)}."
            )

    # Check if updated dates leave existing bookings outside the trip window
    if start_date is not None or end_date is not None:
        from services.itinerary import build_itinerary
        _, it_warnings = build_itinerary(trip_id)
        for w in it_warnings:
            if w not in warnings:
                warnings.append(w)

    return get_trip(trip_id), warnings


def reset_trip(trip_id: str):
    """Reset a single trip: cancel all bookings, clear ledger, restore inventory.
    Does NOT delete the trip itself or touch other trips.
    """
    get_trip(trip_id)  # raises if not found

    with atomic() as cur:
        # Restore inventory for active bookings
        active = cur.execute(
            "SELECT item_type, item_id, traveller_count, check_in, check_out FROM bookings "
            "WHERE trip_id = ? AND status = 'active'",
            (trip_id,),
        ).fetchall()

        for b in active:
            if b["item_type"] == "flight":
                cur.execute(
                    "UPDATE flights SET seats_left = seats_left + ? WHERE id = ?",
                    (b["traveller_count"], b["item_id"]),
                )
            elif b["item_type"] == "stay":
                from helpers import nights_between, rooms_needed
                nights = nights_between(b["check_in"], b["check_out"])
                rooms = rooms_needed(b["traveller_count"])
                cur.execute(
                    "UPDATE stays SET rooms_left = rooms_left + ? WHERE id = ?",
                    (rooms, b["item_id"]),
                )
            elif b["item_type"] == "activity":
                cur.execute(
                    "UPDATE activities SET spots_left = spots_left + ? WHERE id = ?",
                    (b["traveller_count"], b["item_id"]),
                )

        # Delete ledger entries and bookings for this trip only
        cur.execute("DELETE FROM ledger_entries WHERE trip_id = ?", (trip_id,))
        cur.execute("DELETE FROM booking_participants WHERE booking_id IN "
                    "(SELECT id FROM bookings WHERE trip_id = ?)", (trip_id,))
        cur.execute("DELETE FROM bookings WHERE trip_id = ?", (trip_id,))


def reset_demo_data():
    """Restore the full seed state (all inventory, no trips).
    FOR TESTING / DEMO SETUP ONLY — wipes all trips and bookings.
    """
    from db import _write_lock
    from helpers import reset_id_counters
    from seed import seed_database

    with _write_lock:
        with atomic() as cur:
            cur.execute("DELETE FROM ledger_entries")
            cur.execute("DELETE FROM booking_participants")
            cur.execute("DELETE FROM bookings")
            cur.execute("DELETE FROM travellers")
            cur.execute("DELETE FROM trips")
            cur.execute("DELETE FROM flights")
            cur.execute("DELETE FROM stays")
            cur.execute("DELETE FROM activities")
        reset_id_counters()
        seed_database()


def _row_to_dict(row) -> dict:
    d = dict(row)
    if isinstance(d.get("preferences"), str):
        d["preferences"] = json.loads(d["preferences"])
    return d
