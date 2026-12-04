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
    generate_trip_id, resolve_city, resolve_city_with_info,
    format_unsupported_destination_error, city_display,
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

    # Validate cities (exact, alias, region, fuzzy)
    match_notes = []
    origin_code, o_kind, o_note = resolve_city_with_info(origin)
    if not origin_code:
        msg, hint = format_unsupported_destination_error(origin)
        raise TripError(ErrorCode.UNSUPPORTED_ROUTE, msg, next_hint=hint)
    if o_kind == "fuzzy" and o_note:
        match_notes.append(o_note)

    dest_code, d_kind, d_note = resolve_city_with_info(destination)
    if not dest_code:
        msg, hint = format_unsupported_destination_error(destination)
        raise TripError(ErrorCode.UNSUPPORTED_ROUTE, msg, next_hint=hint)
    if d_kind == "fuzzy" and d_note:
        match_notes.append(d_note)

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
        "match_notes": match_notes,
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
    traveller_count: Optional[int] = None,
    allow_over_budget: bool = False,
) -> tuple[dict, list[str]]:
    """Update trip fields. If traveller_count changes, atomically reprice all active bookings
    with no change fee (refund old + charge new) and rollback everything if any item fails.
    """
    trip = get_trip(trip_id)  # raises if not found

    updates = {}
    warnings = []

    if budget is not None:
        if budget <= 0:
            raise TripError(ErrorCode.VALIDATION_ERROR, "Budget must be positive.")
        updates["budget"] = budget

    if traveller_count is not None:
        if traveller_count <= 0:
            raise TripError(ErrorCode.VALIDATION_ERROR, "Traveller count must be at least 1.")
        if traveller_count != trip["traveller_count"]:
            updates["traveller_count"] = traveller_count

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
        from services.ledger import get_budget, append_entry, KIND_CHARGE, KIND_REFUND
        from helpers import generate_booking_id, nights_between, rooms_needed

        bud_before = get_budget(trip_id)
        effective_budget = updates.get("budget", trip["budget"])
        new_tc = updates.get("traveller_count")

        with atomic() as cur:
            if new_tc is not None:
                active_bks = cur.execute(
                    "SELECT * FROM bookings WHERE trip_id=? AND status='active' ORDER BY created_at",
                    (trip_id,),
                ).fetchall()
                net_delta = 0
                now = datetime.utcnow().isoformat()

                for bk in active_bks:
                    bk = dict(bk)
                    old_tc = bk["traveller_count"]
                    old_price = bk["price"]
                    itype = bk["item_type"]
                    item_id = bk["item_id"]

                    if itype == "flight":
                        fl = cur.execute("SELECT price_per_person FROM flights WHERE id=?", (item_id,)).fetchone()
                        if not fl:
                            raise TripError(ErrorCode.NOT_FOUND, f"Flight '{item_id}' not found.")
                        new_price = fl["price_per_person"] * new_tc
                        delta = new_tc - old_tc
                        if delta > 0:
                            cur.execute(
                                "UPDATE flights SET seats_left = seats_left - ? WHERE id=? AND seats_left >= ?",
                                (delta, item_id, delta),
                            )
                            if cur.rowcount == 0:
                                raise TripError(
                                    ErrorCode.SOLD_OUT,
                                    f"Cannot increase to {new_tc} travellers: flight '{item_id}' does not have {delta} extra seat(s).",
                                    next_hint="Cancel or change this flight first, or choose fewer travellers.",
                                )
                        elif delta < 0:
                            cur.execute(
                                "UPDATE flights SET seats_left = seats_left + ? WHERE id=?",
                                (-delta, item_id),
                            )
                    elif itype == "stay":
                        st = cur.execute("SELECT price_per_night FROM stays WHERE id=?", (item_id,)).fetchone()
                        if not st:
                            raise TripError(ErrorCode.NOT_FOUND, f"Stay '{item_id}' not found.")
                        nights = nights_between(bk["check_in"], bk["check_out"])
                        old_rooms = rooms_needed(old_tc)
                        new_rooms = rooms_needed(new_tc)
                        new_price = st["price_per_night"] * nights * new_rooms
                        delta_rooms = new_rooms - old_rooms
                        if delta_rooms > 0:
                            cur.execute(
                                "UPDATE stays SET rooms_left = rooms_left - ? WHERE id=? AND rooms_left >= ?",
                                (delta_rooms, item_id, delta_rooms),
                            )
                            if cur.rowcount == 0:
                                raise TripError(
                                    ErrorCode.SOLD_OUT,
                                    f"Cannot increase to {new_tc} travellers: stay '{item_id}' does not have {delta_rooms} extra room(s).",
                                    next_hint="Cancel or change this stay first, or choose fewer travellers.",
                                )
                        elif delta_rooms < 0:
                            cur.execute(
                                "UPDATE stays SET rooms_left = rooms_left + ? WHERE id=?",
                                (-delta_rooms, item_id),
                            )
                    else:  # activity
                        ac = cur.execute("SELECT price_per_person FROM activities WHERE id=?", (item_id,)).fetchone()
                        if not ac:
                            raise TripError(ErrorCode.NOT_FOUND, f"Activity '{item_id}' not found.")
                        new_price = ac["price_per_person"] * new_tc
                        delta = new_tc - old_tc
                        if delta > 0:
                            cur.execute(
                                "UPDATE activities SET spots_left = spots_left - ? WHERE id=? AND spots_left >= ?",
                                (delta, item_id, delta),
                            )
                            if cur.rowcount == 0:
                                raise TripError(
                                    ErrorCode.SOLD_OUT,
                                    f"Cannot increase to {new_tc} travellers: activity '{item_id}' does not have {delta} extra spot(s).",
                                    next_hint="Cancel or change this activity first, or choose fewer travellers.",
                                )
                        elif delta < 0:
                            cur.execute(
                                "UPDATE activities SET spots_left = spots_left + ? WHERE id=?",
                                (-delta, item_id),
                            )

                    new_bk_id = generate_booking_id(cur)
                    cur.execute("UPDATE bookings SET status='replaced' WHERE id=?", (bk["id"],))
                    cur.execute(
                        "INSERT INTO bookings (id,trip_id,item_type,item_id,status,price,traveller_count,check_in,check_out,date,parent_booking_id,created_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (new_bk_id, trip_id, itype, item_id, "active", new_price, new_tc,
                         bk["check_in"], bk["check_out"], bk["date"], bk["id"], now),
                    )
                    append_entry(
                        trip_id, bk["id"], KIND_REFUND, old_price,
                        f"Traveller count update ({old_tc}->{new_tc}): refund old {itype} {bk['id']}", cur,
                    )
                    append_entry(
                        trip_id, new_bk_id, KIND_CHARGE, new_price,
                        f"Traveller count update ({old_tc}->{new_tc}): charge {itype} {item_id} (no change fee)", cur,
                    )
                    net_delta += (new_price - old_price)

                if net_delta > 0 and not allow_over_budget and bud_before and (bud_before.spent + net_delta > effective_budget):
                    shortfall = (bud_before.spent + net_delta) - effective_budget
                    raise TripError(
                        ErrorCode.OVER_BUDGET,
                        f"Updating to {new_tc} travellers adds {format_inr(net_delta)}, exceeding budget by {format_inr(shortfall)}.",
                        next_hint="Call update_trip again with allow_over_budget=true if the user agrees.",
                    )

            set_clause = ", ".join(f"{k} = ?" for k in updates)
            values = list(updates.values()) + [trip_id]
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
