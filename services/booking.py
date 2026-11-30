"""
Booking service — book, change, cancel with atomic transactions and inventory management.
Every write is in a BEGIN IMMEDIATE transaction. No partial commits.
"""

import json
import logging
import math
from datetime import datetime, timedelta
from typing import Optional

from config import (
    ErrorCode, REFUND_RATE,
    FLIGHT_CHANGE_FEE_PER_TRAVELLER, STAY_CHANGE_FEE, ACTIVITY_CHANGE_FEE,
)
from db import atomic, query, query_one
from helpers import (
    generate_booking_id, detect_item_type, format_inr,
    rooms_needed, nights_between, validate_date_in_seed_range, parse_date,
)
from services.ledger import append_entry, get_budget, budget_guard, KIND_CHARGE, KIND_REFUND, KIND_FEE
from services.trip import get_trip, TripError

logger = logging.getLogger("trippilot.booking")


class BookingError(Exception):
    def __init__(self, error_code: str, message: str, next_hint: str = ""):
        self.error_code = error_code
        self.message = message
        self.next_hint = next_hint
        super().__init__(message)


# ── Price Calculation ────────────────────────────────────────────────

def _calc_flight_price(flight_row: dict, traveller_count: int) -> int:
    return flight_row["price_per_person"] * traveller_count


def _calc_stay_price(stay_row: dict, traveller_count: int, check_in: str, check_out: str) -> tuple[int, int, int]:
    """Returns (total_price, nights, rooms)."""
    nights = nights_between(check_in, check_out)
    rooms = rooms_needed(traveller_count)
    return stay_row["price_per_night"] * nights * rooms, nights, rooms


def _calc_activity_price(activity_row: dict, traveller_count: int) -> int:
    return activity_row["price_per_person"] * traveller_count


def _calc_refund(price: int, item_type: str) -> tuple[int, int]:
    """Returns (refund_amount, fee_kept)."""
    rate = REFUND_RATE[item_type]
    refund = int(price * rate)
    fee_kept = price - refund
    return refund, fee_kept


# ── Core Operations ──────────────────────────────────────────────────

def book_item(
    trip_id: str,
    item_id: str,
    check_in: Optional[str] = None,
    check_out: Optional[str] = None,
    date: Optional[str] = None,
    allow_over_budget: bool = False,
) -> dict:
    """Book a flight, stay, or activity. Returns booking dict."""
    trip = get_trip(trip_id)
    traveller_count = trip["traveller_count"]
    item_type = detect_item_type(item_id)

    if item_type is None:
        raise BookingError(ErrorCode.NOT_FOUND, f"Unknown item ID format: '{item_id}'. IDs start with FL-, ST-, or AC-.")

    # Check not already actively booked in this trip (scoped by date/overlap for activities and stays)
    if item_type == "activity" and date:
        existing = query_one(
            "SELECT id FROM bookings WHERE trip_id=? AND item_id=? AND date=? AND status='active'",
            (trip_id, item_id, date),
        )
    elif item_type == "stay" and check_in and check_out:
        existing = query_one(
            "SELECT id FROM bookings WHERE trip_id=? AND item_id=? AND status='active' AND check_in < ? AND check_out > ?",
            (trip_id, item_id, check_out, check_in),
        )
    else:
        existing = query_one(
            "SELECT id FROM bookings WHERE trip_id=? AND item_id=? AND status='active'",
            (trip_id, item_id),
        )
    if existing:
        raise BookingError(
            ErrorCode.ALREADY_ACTIVE,
            f"Item '{item_id}' is already actively booked in this trip (booking {existing['id']}). "
            "Cancel or change that booking first."
        )

    now = datetime.utcnow().isoformat()

    if item_type == "flight":
        return _book_flight(trip, item_id, traveller_count, date, allow_over_budget, now)
    elif item_type == "stay":
        if not check_in or not check_out:
            raise BookingError(ErrorCode.VALIDATION_ERROR, "check_in and check_out are required for stays.",
                               next_hint="Provide check_in and check_out in YYYY-MM-DD format.")
        return _book_stay(trip, item_id, traveller_count, check_in, check_out, allow_over_budget, now)
    else:
        if not date:
            raise BookingError(ErrorCode.VALIDATION_ERROR, "date is required for activities.",
                               next_hint="Provide date in YYYY-MM-DD format.")
        return _book_activity(trip, item_id, traveller_count, date, allow_over_budget, now)


def _book_flight(trip, item_id, traveller_count, date, allow_over_budget, now):
    trip_id = trip["id"]
    row = query_one("SELECT * FROM flights WHERE id=?", (item_id,))
    if not row:
        raise BookingError(ErrorCode.NOT_FOUND, f"Flight '{item_id}' not found.",
                           next_hint="Call search_flights to find valid flight IDs.")

    flight = dict(row)
    valid_routes = ((trip["origin"], trip["destination"]), (trip["destination"], trip["origin"]))
    if (flight["origin"], flight["destination"]) not in valid_routes:
        raise BookingError(
            ErrorCode.VALIDATION_ERROR,
            f"Flight '{item_id}' is for {flight['origin']}->{flight['destination']}, which does not match your trip {trip['origin']}<->{trip['destination']}.",
            next_hint="Call search_flights for your trip's origin and destination.",
        )

    effective_date = date or flight["date"]
    if date and date != flight["date"]:
        raise BookingError(
            ErrorCode.VALIDATION_ERROR,
            f"Flight '{item_id}' is scheduled for {flight['date']}, not {date}.",
            next_hint=f"Call search_flights for date {date} to get a flight scheduled on that date.",
        )
    if effective_date < trip["start_date"] or effective_date > trip["end_date"]:
        raise BookingError(
            ErrorCode.VALIDATION_ERROR,
            f"Flight date {effective_date} is outside your trip dates ({trip['start_date']} to {trip['end_date']}).",
            next_hint="Pick a flight within your trip dates or call update_trip to change trip dates.",
        )

    if flight["seats_left"] < traveller_count:
        raise BookingError(
            ErrorCode.SOLD_OUT,
            f"Flight '{item_id}' has only {flight['seats_left']} seat(s) left, but you need {traveller_count}."
        )

    price = _calc_flight_price(flight, traveller_count)
    _check_budget(trip_id, price, allow_over_budget)

    with atomic() as cur:
        booking_id = generate_booking_id(cur)
        # Decrement inventory (guarded)
        cur.execute(
            "UPDATE flights SET seats_left = seats_left - ? WHERE id = ? AND seats_left >= ?",
            (traveller_count, item_id, traveller_count),
        )
        if cur.rowcount == 0:
            raise BookingError(ErrorCode.SOLD_OUT, f"Flight '{item_id}' just sold out. Please search again.")

        # Create booking
        cur.execute(
            "INSERT INTO bookings (id,trip_id,item_type,item_id,status,price,traveller_count,date,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (booking_id, trip_id, "flight", item_id, "active", price, traveller_count,
             date or flight["date"], now),
        )

        # Charge ledger
        append_entry(trip_id, booking_id, KIND_CHARGE, price,
                     f"Flight {item_id} for {traveller_count} traveller(s) on {date or flight['date']}", cur)

    return _get_booking_dict(booking_id)


def _book_stay(trip, item_id, traveller_count, check_in, check_out, allow_over_budget, now):
    trip_id = trip["id"]
    try:
        validate_date_in_seed_range(check_in)
        validate_date_in_seed_range(check_out)
    except ValueError as e:
        raise BookingError(ErrorCode.INVALID_DATE, str(e))

    row = query_one("SELECT * FROM stays WHERE id=?", (item_id,))
    if not row:
        raise BookingError(ErrorCode.NOT_FOUND, f"Stay '{item_id}' not found.",
                           next_hint="Call search_stays to find valid stay IDs.")

    stay = dict(row)
    if stay["city"] != trip["destination"]:
        raise BookingError(
            ErrorCode.VALIDATION_ERROR,
            f"Stay '{item_id}' is in {stay['city']}, but your trip destination is {trip['destination']}.",
            next_hint=f"Call search_stays for city {trip['destination']}.",
        )
    if check_in < trip["start_date"] or check_out > trip["end_date"]:
        raise BookingError(
            ErrorCode.VALIDATION_ERROR,
            f"Stay dates {check_in} to {check_out} are outside your trip dates ({trip['start_date']} to {trip['end_date']}).",
            next_hint="Use check-in/check-out dates within your trip dates or call update_trip first.",
        )

    price, nights, rooms = _calc_stay_price(stay, traveller_count, check_in, check_out)
    if nights <= 0:
        raise BookingError(ErrorCode.INVALID_DATE, "Check-out must be after check-in.")

    if stay["rooms_left"] < rooms:
        raise BookingError(
            ErrorCode.SOLD_OUT,
            f"Stay '{item_id}' has only {stay['rooms_left']} room(s) left, but you need {rooms} for {traveller_count} traveller(s)."
        )

    _check_budget(trip_id, price, allow_over_budget)

    with atomic() as cur:
        booking_id = generate_booking_id(cur)
        cur.execute(
            "UPDATE stays SET rooms_left = rooms_left - ? WHERE id = ? AND rooms_left >= ?",
            (rooms, item_id, rooms),
        )
        if cur.rowcount == 0:
            raise BookingError(ErrorCode.SOLD_OUT, f"Stay '{item_id}' just sold out. Please search again.")

        cur.execute(
            "INSERT INTO bookings (id,trip_id,item_type,item_id,status,price,traveller_count,check_in,check_out,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (booking_id, trip_id, "stay", item_id, "active", price, traveller_count,
             check_in, check_out, now),
        )
        append_entry(trip_id, booking_id, KIND_CHARGE, price,
                     f"Stay {item_id}: {nights} night(s), {rooms} room(s), {check_in} to {check_out}", cur)

    return _get_booking_dict(booking_id)


def _book_activity(trip, item_id, traveller_count, date, allow_over_budget, now):
    trip_id = trip["id"]
    try:
        validate_date_in_seed_range(date)
    except ValueError as e:
        raise BookingError(ErrorCode.INVALID_DATE, str(e))

    row = query_one("SELECT * FROM activities WHERE id=?", (item_id,))
    if not row:
        raise BookingError(ErrorCode.NOT_FOUND, f"Activity '{item_id}' not found.",
                           next_hint="Call search_activities to find valid activity IDs.")

    activity = dict(row)
    if activity["city"] != trip["destination"]:
        raise BookingError(
            ErrorCode.VALIDATION_ERROR,
            f"Activity '{item_id}' is in {activity['city']}, but your trip destination is {trip['destination']}.",
            next_hint=f"Call search_activities for city {trip['destination']}.",
        )
    if date < trip["start_date"] or date > trip["end_date"]:
        raise BookingError(
            ErrorCode.VALIDATION_ERROR,
            f"Activity date {date} is outside your trip dates ({trip['start_date']} to {trip['end_date']}).",
            next_hint="Pick an activity date within your trip dates.",
        )
    active_stays = query(
        "SELECT check_in, check_out FROM bookings WHERE trip_id=? AND item_type='stay' AND status='active'",
        (trip_id,),
    )
    if active_stays and not any(s["check_in"] <= date < s["check_out"] for s in active_stays):
        raise BookingError(
            ErrorCode.VALIDATION_ERROR,
            f"Activity date {date} is outside your booked stay dates.",
            next_hint="Pick a date covered by your stay or update your stay dates first.",
        )

    if activity["spots_left"] < traveller_count:
        raise BookingError(
            ErrorCode.SOLD_OUT,
            f"Activity '{item_id}' has only {activity['spots_left']} spot(s) left, but you need {traveller_count}."
        )

    price = _calc_activity_price(activity, traveller_count)
    _check_budget(trip_id, price, allow_over_budget)

    with atomic() as cur:
        booking_id = generate_booking_id(cur)
        cur.execute(
            "UPDATE activities SET spots_left = spots_left - ? WHERE id = ? AND spots_left >= ?",
            (traveller_count, item_id, traveller_count),
        )
        if cur.rowcount == 0:
            raise BookingError(ErrorCode.SOLD_OUT, f"Activity '{item_id}' just sold out. Please search again.")

        cur.execute(
            "INSERT INTO bookings (id,trip_id,item_type,item_id,status,price,traveller_count,date,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (booking_id, trip_id, "activity", item_id, "active", price, traveller_count, date, now),
        )
        append_entry(trip_id, booking_id, KIND_CHARGE, price,
                     f"Activity {item_id} on {date} for {traveller_count} participant(s)", cur)

    return _get_booking_dict(booking_id)


def _check_budget(trip_id: str, amount: int, allow_over: bool):
    ok, shortfall = budget_guard(trip_id, amount, allow_over)
    if not ok:
        budget = get_budget(trip_id)
        raise BookingError(
            ErrorCode.OVER_BUDGET,
            f"This booking costs {format_inr(amount)} but you only have {format_inr(budget.remaining)} remaining. "
            f"Shortfall: {format_inr(shortfall)}. "
            f"Call again with allow_over_budget=true if the user agrees to exceed the budget."
        )


# ── Cancel ───────────────────────────────────────────────────────────

def cancel_booking(trip_id: str, booking_id: str) -> dict:
    """Cancel a booking. Idempotent: cancelling twice returns ALREADY_CANCELLED."""
    get_trip(trip_id)

    bk = query_one("SELECT * FROM bookings WHERE id=? AND trip_id=?", (booking_id, trip_id))
    if not bk:
        raise BookingError(ErrorCode.NOT_FOUND, f"Booking '{booking_id}' not found in trip '{trip_id}'.")

    bk = dict(bk)
    if bk["status"] == "cancelled":
        raise BookingError(
            ErrorCode.ALREADY_CANCELLED,
            f"Booking '{booking_id}' was already cancelled. No changes made."
        )
    if bk["status"] == "replaced":
        raise BookingError(
            ErrorCode.ALREADY_CANCELLED,
            f"Booking '{booking_id}' was already replaced by another booking. No changes made."
        )

    item_type = bk["item_type"]
    price = bk["price"]
    traveller_count = bk["traveller_count"]
    refund_amount, fee_kept = _calc_refund(price, item_type)

    now = datetime.utcnow().isoformat()

    with atomic() as cur:
        # Restore inventory
        _restore_inventory(cur, bk)

        # Mark cancelled
        cur.execute("UPDATE bookings SET status='cancelled' WHERE id=?", (booking_id,))

        # Ledger refund
        append_entry(
            trip_id, booking_id, KIND_REFUND, refund_amount,
            f"Cancellation refund for {item_type} booking {booking_id} "
            f"({int(REFUND_RATE[item_type]*100)}% of {format_inr(price)})",
            cur,
        )

    return {
        "booking_id": booking_id,
        "status": "cancelled",
        "original_price": price,
        "refund_amount": refund_amount,
        "fee_kept": fee_kept,
        "refund_pct": int(REFUND_RATE[item_type] * 100),
        "message": (
            f"Booking {booking_id} cancelled. Refund: {format_inr(refund_amount)} "
            f"({int(REFUND_RATE[item_type]*100)}%). "
            + (f"Cancellation fee kept: {format_inr(fee_kept)}." if fee_kept else "Full refund.")
        ),
    }


def _restore_inventory(cur, bk: dict):
    """Restore inventory for a booking (called inside atomic())."""
    item_type = bk["item_type"]
    item_id = bk["item_id"]
    traveller_count = bk["traveller_count"]

    if item_type == "flight":
        cur.execute(
            "UPDATE flights SET seats_left = seats_left + ? WHERE id=?",
            (traveller_count, item_id),
        )
    elif item_type == "stay":
        rooms = rooms_needed(traveller_count)
        cur.execute(
            "UPDATE stays SET rooms_left = rooms_left + ? WHERE id=?",
            (rooms, item_id),
        )
    elif item_type == "activity":
        cur.execute(
            "UPDATE activities SET spots_left = spots_left + ? WHERE id=?",
            (traveller_count, item_id),
        )


# ── Change ───────────────────────────────────────────────────────────

def change_booking(
    trip_id: str,
    booking_id: str,
    new_item_id: Optional[str] = None,
    new_date: Optional[str] = None,
    new_check_in: Optional[str] = None,
    new_check_out: Optional[str] = None,
    allow_over_budget: bool = False,
) -> dict:
    """Change a booking atomically. Refunds old, charges new, applies fee.
    All three ledger entries happen in one transaction or none do.
    """
    get_trip(trip_id)

    bk = query_one("SELECT * FROM bookings WHERE id=? AND trip_id=?", (booking_id, trip_id))
    if not bk:
        raise BookingError(ErrorCode.NOT_FOUND, f"Booking '{booking_id}' not found in trip '{trip_id}'.")

    bk = dict(bk)
    if bk["status"] == "cancelled":
        raise BookingError(ErrorCode.ALREADY_CANCELLED, f"Booking '{booking_id}' is already cancelled.")
    if bk["status"] == "replaced":
        raise BookingError(ErrorCode.ALREADY_CANCELLED, f"Booking '{booking_id}' has already been replaced.")

    item_type = bk["item_type"]
    old_price = bk["price"]
    traveller_count = bk["traveller_count"]

    # Determine new item
    if new_item_id and detect_item_type(new_item_id) != item_type:
        raise BookingError(
            ErrorCode.VALIDATION_ERROR,
            f"Cannot change item type. Original booking is a {item_type}; new item is a {detect_item_type(new_item_id)}."
        )

    target_id = new_item_id or bk["item_id"]
    now = datetime.utcnow().isoformat()

    if item_type == "flight":
        return _change_flight(trip_id, bk, new_item_id, new_date, old_price, traveller_count, allow_over_budget, now)
    elif item_type == "stay":
        ci = new_check_in or bk["check_in"]
        co = new_check_out or bk["check_out"]
        return _change_stay(trip_id, bk, target_id, ci, co, old_price, traveller_count, allow_over_budget, now)
    else:
        return _change_activity(trip_id, bk, target_id, new_date or bk["date"], old_price, traveller_count, allow_over_budget, now)


def _resolve_flight_on_date(old_flight: dict, new_date: str, traveller_count: int) -> dict:
    """Find the same airline and nearest departure time on new_date."""
    try:
        validate_date_in_seed_range(new_date)
    except ValueError as e:
        raise BookingError(ErrorCode.INVALID_DATE, str(e),
                           next_hint="Use a date within the supported 120-day window.")

    candidates = query(
        "SELECT * FROM flights WHERE origin=? AND destination=? AND date=? AND seats_left >= ?",
        (old_flight["origin"], old_flight["destination"], new_date, traveller_count),
    )
    if not candidates:
        raise BookingError(
            ErrorCode.NOT_FOUND,
            f"No available flights found for {old_flight['origin']}->{old_flight['destination']} on {new_date}.",
            next_hint=f"Call search_flights for {old_flight['origin']} to {old_flight['destination']} on {new_date}.",
        )

    def _to_min(hhmm: str) -> int:
        h, m = map(int, hhmm.split(":"))
        return h * 60 + m

    target_min = _to_min(old_flight["departure_time"])
    same_airline = [dict(c) for c in candidates if c["airline"] == old_flight["airline"]]
    pool = same_airline if same_airline else [dict(c) for c in candidates]
    return min(pool, key=lambda c: abs(_to_min(c["departure_time"]) - target_min))


def _change_flight(trip_id, old_bk, new_item_id, new_date, old_price, traveller_count, allow_over_budget, now):
    if new_item_id is None:
        old_row = query_one("SELECT * FROM flights WHERE id=?", (old_bk["item_id"],))
        if not old_row:
            raise BookingError(ErrorCode.NOT_FOUND, f"Original flight '{old_bk['item_id']}' not found.")
        old_flight = dict(old_row)
        if new_date and new_date != old_flight["date"]:
            flight = _resolve_flight_on_date(old_flight, new_date, traveller_count)
            new_item_id = flight["id"]
        else:
            flight = old_flight
            new_item_id = old_bk["item_id"]
    else:
        row = query_one("SELECT * FROM flights WHERE id=?", (new_item_id,))
        if not row:
            raise BookingError(ErrorCode.NOT_FOUND, f"Flight '{new_item_id}' not found.",
                               next_hint="Call search_flights to find a valid flight ID.")
        flight = dict(row)
        if new_date and new_date != flight["date"]:
            raise BookingError(
                ErrorCode.VALIDATION_ERROR,
                f"Flight '{new_item_id}' is scheduled for {flight['date']}, not {new_date}.",
                next_hint=f"Call search_flights for {new_date} to get a flight ID on that date.",
            )

    # Check new availability (need traveller_count seats)
    # If same item_id, inventory will be restored and re-taken, net = 0
    seats_check = flight["seats_left"]
    if new_item_id != old_bk["item_id"]:
        if seats_check < traveller_count:
            raise BookingError(ErrorCode.SOLD_OUT, f"New flight '{new_item_id}' doesn't have enough seats.")

    new_price = _calc_flight_price(flight, traveller_count)
    fee = FLIGHT_CHANGE_FEE_PER_TRAVELLER * traveller_count
    net_cost = new_price + fee - old_price  # could be negative (cheaper flight)

    if net_cost > 0:
        _check_budget(trip_id, net_cost, allow_over_budget)

    flight_date = new_date or flight["date"]

    with atomic() as cur:
        new_booking_id = generate_booking_id(cur)
        # Restore old inventory
        _restore_inventory(cur, old_bk)

        # Mark old booking replaced
        cur.execute("UPDATE bookings SET status='replaced' WHERE id=?", (old_bk["id"],))

        # Decrement new inventory
        cur.execute(
            "UPDATE flights SET seats_left = seats_left - ? WHERE id=? AND seats_left >= ?",
            (traveller_count, new_item_id, traveller_count),
        )
        if cur.rowcount == 0:
            raise BookingError(ErrorCode.SOLD_OUT, f"Flight '{new_item_id}' just sold out.")

        # New booking
        cur.execute(
            "INSERT INTO bookings (id,trip_id,item_type,item_id,status,price,traveller_count,date,parent_booking_id,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (new_booking_id, trip_id, "flight", new_item_id, "active",
             new_price, traveller_count, flight_date, old_bk["id"], now),
        )

        # Three ledger entries
        append_entry(trip_id, old_bk["id"], KIND_REFUND, old_price,
                     f"Change: full refund of old flight booking {old_bk['id']}", cur)
        append_entry(trip_id, new_booking_id, KIND_CHARGE, new_price,
                     f"Change: new flight {new_item_id} for {traveller_count} traveller(s)", cur)
        if fee > 0:
            append_entry(trip_id, new_booking_id, KIND_FEE, fee,
                         f"Flight change fee: {format_inr(FLIGHT_CHANGE_FEE_PER_TRAVELLER)}/traveller × {traveller_count}", cur)

    return {
        "old_booking_id": old_bk["id"],
        "new_booking_id": new_booking_id,
        "old_price": old_price,
        "new_price": new_price,
        "change_fee": fee,
        "net_cost": net_cost,
        "message": (
            f"Booking changed. Old {old_bk['id']} replaced by {new_booking_id}. "
            f"Old price: {format_inr(old_price)}, new price: {format_inr(new_price)}, "
            f"change fee: {format_inr(fee)}. "
            f"Net {'charge' if net_cost >= 0 else 'saving'}: {format_inr(abs(net_cost))}."
        ),
    }


def _change_stay(trip_id, old_bk, new_item_id, check_in, check_out, old_price, traveller_count, allow_over_budget, now):
    try:
        validate_date_in_seed_range(check_in)
        validate_date_in_seed_range(check_out)
    except ValueError as e:
        raise BookingError(ErrorCode.INVALID_DATE, str(e))

    row = query_one("SELECT * FROM stays WHERE id=?", (new_item_id,))
    if not row:
        raise BookingError(ErrorCode.NOT_FOUND, f"Stay '{new_item_id}' not found.")
    stay = dict(row)

    new_price, nights, rooms = _calc_stay_price(stay, traveller_count, check_in, check_out)
    if nights <= 0:
        raise BookingError(ErrorCode.INVALID_DATE, "Check-out must be after check-in.")

    rooms_check = stay["rooms_left"]
    if new_item_id != old_bk["item_id"] and rooms_check < rooms:
        raise BookingError(ErrorCode.SOLD_OUT, f"Stay '{new_item_id}' doesn't have enough rooms.")

    fee = STAY_CHANGE_FEE
    net_cost = new_price + fee - old_price

    if net_cost > 0:
        _check_budget(trip_id, net_cost, allow_over_budget)

    with atomic() as cur:
        new_booking_id = generate_booking_id(cur)
        _restore_inventory(cur, old_bk)
        cur.execute("UPDATE bookings SET status='replaced' WHERE id=?", (old_bk["id"],))

        cur.execute(
            "UPDATE stays SET rooms_left = rooms_left - ? WHERE id=? AND rooms_left >= ?",
            (rooms, new_item_id, rooms),
        )
        if cur.rowcount == 0:
            raise BookingError(ErrorCode.SOLD_OUT, f"Stay '{new_item_id}' just sold out.")

        cur.execute(
            "INSERT INTO bookings (id,trip_id,item_type,item_id,status,price,traveller_count,check_in,check_out,parent_booking_id,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (new_booking_id, trip_id, "stay", new_item_id, "active",
             new_price, traveller_count, check_in, check_out, old_bk["id"], now),
        )

        append_entry(trip_id, old_bk["id"], KIND_REFUND, old_price,
                     f"Change: full refund of old stay booking {old_bk['id']}", cur)
        append_entry(trip_id, new_booking_id, KIND_CHARGE, new_price,
                     f"Change: new stay {new_item_id}, {nights} night(s), {check_in} to {check_out}", cur)

    return {
        "old_booking_id": old_bk["id"],
        "new_booking_id": new_booking_id,
        "old_price": old_price,
        "new_price": new_price,
        "change_fee": fee,
        "net_cost": net_cost,
        "message": (
            f"Stay changed. Old {old_bk['id']} replaced by {new_booking_id}. "
            f"Old: {format_inr(old_price)}, new: {format_inr(new_price)}. "
            f"No change fee for stays. Net {'charge' if net_cost >= 0 else 'saving'}: {format_inr(abs(net_cost))}."
        ),
    }


def _change_activity(trip_id, old_bk, new_item_id, new_date, old_price, traveller_count, allow_over_budget, now):
    try:
        validate_date_in_seed_range(new_date)
    except ValueError as e:
        raise BookingError(ErrorCode.INVALID_DATE, str(e))

    row = query_one("SELECT * FROM activities WHERE id=?", (new_item_id,))
    if not row:
        raise BookingError(ErrorCode.NOT_FOUND, f"Activity '{new_item_id}' not found.")
    activity = dict(row)

    new_price = _calc_activity_price(activity, traveller_count)
    fee = ACTIVITY_CHANGE_FEE
    net_cost = new_price + fee - old_price

    if net_cost > 0:
        _check_budget(trip_id, net_cost, allow_over_budget)

    if new_item_id != old_bk["item_id"] and activity["spots_left"] < traveller_count:
        raise BookingError(ErrorCode.SOLD_OUT, f"Activity '{new_item_id}' doesn't have enough spots.")

    with atomic() as cur:
        new_booking_id = generate_booking_id(cur)
        _restore_inventory(cur, old_bk)
        cur.execute("UPDATE bookings SET status='replaced' WHERE id=?", (old_bk["id"],))

        cur.execute(
            "UPDATE activities SET spots_left = spots_left - ? WHERE id=? AND spots_left >= ?",
            (traveller_count, new_item_id, traveller_count),
        )
        if cur.rowcount == 0:
            raise BookingError(ErrorCode.SOLD_OUT, f"Activity '{new_item_id}' just sold out.")

        cur.execute(
            "INSERT INTO bookings (id,trip_id,item_type,item_id,status,price,traveller_count,date,parent_booking_id,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (new_booking_id, trip_id, "activity", new_item_id, "active",
             new_price, traveller_count, new_date, old_bk["id"], now),
        )

        append_entry(trip_id, old_bk["id"], KIND_REFUND, old_price,
                     f"Change: full refund of old activity booking {old_bk['id']}", cur)
        append_entry(trip_id, new_booking_id, KIND_CHARGE, new_price,
                     f"Change: new activity {new_item_id} on {new_date}", cur)

    return {
        "old_booking_id": old_bk["id"],
        "new_booking_id": new_booking_id,
        "old_price": old_price,
        "new_price": new_price,
        "change_fee": fee,
        "net_cost": net_cost,
        "message": (
            f"Activity changed. Old {old_bk['id']} replaced by {new_booking_id}. "
            f"Old: {format_inr(old_price)}, new: {format_inr(new_price)}. "
            f"No change fee for activities. Net {'charge' if net_cost >= 0 else 'saving'}: {format_inr(abs(net_cost))}."
        ),
    }


def shift_trip(trip_id: str, days: int, allow_over_budget: bool = False) -> dict:
    """Atomically shift trip dates and every active booking by `days`.
    Rolls back everything if any item cannot move or budget is exceeded.
    """
    if days == 0:
        raise BookingError(ErrorCode.VALIDATION_ERROR, "days must be non-zero.",
                           next_hint="Provide a positive or negative integer number of days.")

    trip = get_trip(trip_id)
    new_start = (parse_date(trip["start_date"]) + timedelta(days=days)).isoformat()
    new_end = (parse_date(trip["end_date"]) + timedelta(days=days)).isoformat()
    try:
        validate_date_in_seed_range(new_start)
        validate_date_in_seed_range(new_end)
    except ValueError as e:
        raise BookingError(ErrorCode.INVALID_DATE, str(e),
                           next_hint="Shift fewer days so the trip stays within the 120-day window.")

    bud_before = get_budget(trip_id)
    active_bks = [dict(r) for r in query(
        "SELECT * FROM bookings WHERE trip_id=? AND status='active' ORDER BY created_at",
        (trip_id,),
    )]

    now = datetime.utcnow().isoformat()
    moved = []
    total_fee = 0
    total_net = 0

    with atomic() as cur:
        for bk in active_bks:
            itype = bk["item_type"]
            tc = bk["traveller_count"]
            old_price = bk["price"]
            new_bk_id = generate_booking_id(cur)

            if itype == "flight":
                old_fl = cur.execute("SELECT * FROM flights WHERE id=?", (bk["item_id"],)).fetchone()
                if not old_fl:
                    raise BookingError(ErrorCode.NOT_FOUND, f"Flight '{bk['item_id']}' not found.")
                old_fl = dict(old_fl)
                target_date = (parse_date(bk["date"] or old_fl["date"]) + timedelta(days=days)).isoformat()
                _restore_inventory(cur, bk)
                new_fl = _resolve_flight_on_date(old_fl, target_date, tc)
                new_price = _calc_flight_price(new_fl, tc)
                fee = FLIGHT_CHANGE_FEE_PER_TRAVELLER * tc
                cur.execute("UPDATE bookings SET status='replaced' WHERE id=?", (bk["id"],))
                cur.execute(
                    "UPDATE flights SET seats_left = seats_left - ? WHERE id=? AND seats_left >= ?",
                    (tc, new_fl["id"], tc),
                )
                if cur.rowcount == 0:
                    raise BookingError(ErrorCode.SOLD_OUT, f"Flight '{new_fl['id']}' has no seats left on {target_date}.")
                cur.execute(
                    "INSERT INTO bookings (id,trip_id,item_type,item_id,status,price,traveller_count,date,parent_booking_id,created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (new_bk_id, trip_id, "flight", new_fl["id"], "active", new_price, tc, target_date, bk["id"], now),
                )
                append_entry(trip_id, bk["id"], KIND_REFUND, old_price, f"Shift trip: refund old flight {bk['id']}", cur)
                append_entry(trip_id, new_bk_id, KIND_CHARGE, new_price, f"Shift trip: flight {new_fl['id']} on {target_date}", cur)
                if fee > 0:
                    append_entry(trip_id, new_bk_id, KIND_FEE, fee, f"Shift trip flight change fee", cur)
                total_fee += fee
                total_net += (new_price + fee - old_price)
                moved.append({"old_booking_id": bk["id"], "new_booking_id": new_bk_id, "type": "flight", "new_date": target_date})

            elif itype == "stay":
                new_ci = (parse_date(bk["check_in"]) + timedelta(days=days)).isoformat()
                new_co = (parse_date(bk["check_out"]) + timedelta(days=days)).isoformat()
                try:
                    validate_date_in_seed_range(new_ci)
                    validate_date_in_seed_range(new_co)
                except ValueError as e:
                    raise BookingError(ErrorCode.INVALID_DATE, str(e))
                stay = cur.execute("SELECT * FROM stays WHERE id=?", (bk["item_id"],)).fetchone()
                if not stay:
                    raise BookingError(ErrorCode.NOT_FOUND, f"Stay '{bk['item_id']}' not found.")
                stay = dict(stay)
                new_price, nights, rooms = _calc_stay_price(stay, tc, new_ci, new_co)
                _restore_inventory(cur, bk)
                cur.execute("UPDATE bookings SET status='replaced' WHERE id=?", (bk["id"],))
                cur.execute(
                    "UPDATE stays SET rooms_left = rooms_left - ? WHERE id=? AND rooms_left >= ?",
                    (rooms, bk["item_id"], rooms),
                )
                if cur.rowcount == 0:
                    raise BookingError(ErrorCode.SOLD_OUT, f"Stay '{bk['item_id']}' has no rooms left.")
                cur.execute(
                    "INSERT INTO bookings (id,trip_id,item_type,item_id,status,price,traveller_count,check_in,check_out,parent_booking_id,created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (new_bk_id, trip_id, "stay", bk["item_id"], "active", new_price, tc, new_ci, new_co, bk["id"], now),
                )
                append_entry(trip_id, bk["id"], KIND_REFUND, old_price, f"Shift trip: refund old stay {bk['id']}", cur)
                append_entry(trip_id, new_bk_id, KIND_CHARGE, new_price, f"Shift trip: stay {bk['item_id']} {new_ci} to {new_co}", cur)
                total_net += (new_price - old_price)
                moved.append({"old_booking_id": bk["id"], "new_booking_id": new_bk_id, "type": "stay", "new_check_in": new_ci, "new_check_out": new_co})

            elif itype == "activity":
                new_act_date = (parse_date(bk["date"]) + timedelta(days=days)).isoformat()
                try:
                    validate_date_in_seed_range(new_act_date)
                except ValueError as e:
                    raise BookingError(ErrorCode.INVALID_DATE, str(e))
                act = cur.execute("SELECT * FROM activities WHERE id=?", (bk["item_id"],)).fetchone()
                if not act:
                    raise BookingError(ErrorCode.NOT_FOUND, f"Activity '{bk['item_id']}' not found.")
                act = dict(act)
                new_price = _calc_activity_price(act, tc)
                _restore_inventory(cur, bk)
                cur.execute("UPDATE bookings SET status='replaced' WHERE id=?", (bk["id"],))
                cur.execute(
                    "UPDATE activities SET spots_left = spots_left - ? WHERE id=? AND spots_left >= ?",
                    (tc, bk["item_id"], tc),
                )
                if cur.rowcount == 0:
                    raise BookingError(ErrorCode.SOLD_OUT, f"Activity '{bk['item_id']}' has no spots left.")
                cur.execute(
                    "INSERT INTO bookings (id,trip_id,item_type,item_id,status,price,traveller_count,date,parent_booking_id,created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (new_bk_id, trip_id, "activity", bk["item_id"], "active", new_price, tc, new_act_date, bk["id"], now),
                )
                append_entry(trip_id, bk["id"], KIND_REFUND, old_price, f"Shift trip: refund old activity {bk['id']}", cur)
                append_entry(trip_id, new_bk_id, KIND_CHARGE, new_price, f"Shift trip: activity {bk['item_id']} on {new_act_date}", cur)
                total_net += (new_price - old_price)
                moved.append({"old_booking_id": bk["id"], "new_booking_id": new_bk_id, "type": "activity", "new_date": new_act_date})

        if total_net > 0 and not allow_over_budget and bud_before and (bud_before.spent + total_net > bud_before.total):
            shortfall = (bud_before.spent + total_net) - bud_before.total
            raise BookingError(
                ErrorCode.OVER_BUDGET,
                f"Shifting this trip costs {format_inr(total_net)} net, exceeding your remaining budget by {format_inr(shortfall)}.",
                next_hint="Call shift_trip again with allow_over_budget=true if the user agrees.",
            )

        cur.execute("UPDATE trips SET start_date=?, end_date=? WHERE id=?", (new_start, new_end, trip_id))

    from services.itinerary import build_itinerary
    itinerary_days, warnings = build_itinerary(trip_id)
    return {
        "trip_id": trip_id,
        "days_shifted": days,
        "new_start_date": new_start,
        "new_end_date": new_end,
        "moved_bookings": moved,
        "change_fee": total_fee,
        "net_cost": total_net,
        "itinerary": itinerary_days,
        "warnings": warnings,
    }


# ── Query ────────────────────────────────────────────────────────────

def get_booking(trip_id: str, booking_id: str) -> dict:
    """Get a single booking with item details and ledger entries."""
    get_trip(trip_id)
    bk = query_one("SELECT * FROM bookings WHERE id=? AND trip_id=?", (booking_id, trip_id))
    if not bk:
        raise BookingError(ErrorCode.NOT_FOUND, f"Booking '{booking_id}' not found in trip '{trip_id}'.")
    return _get_booking_dict(booking_id)


def get_all_bookings(trip_id: str) -> tuple[list[dict], list[dict]]:
    """Return (active_bookings, cancelled_or_replaced_bookings) for a trip."""
    all_bks = query("SELECT * FROM bookings WHERE trip_id=? ORDER BY created_at", (trip_id,))
    active = []
    inactive = []
    for bk in all_bks:
        d = _get_booking_dict(bk["id"])
        if bk["status"] == "active":
            active.append(d)
        else:
            inactive.append(d)
    return active, inactive


def _get_booking_dict(booking_id: str) -> dict:
    """Fetch and enrich a booking with item details and ledger summary."""
    bk = query_one("SELECT * FROM bookings WHERE id=?", (booking_id,))
    if not bk:
        return {}
    bk = dict(bk)

    # Fetch item details
    item_type = bk["item_type"]
    item_id = bk["item_id"]
    if item_type == "flight":
        item = query_one("SELECT airline, departure_time, arrival_time FROM flights WHERE id=?", (item_id,))
        if item:
            bk["item_name"] = f"{item['airline']} {item['departure_time']}–{item['arrival_time']}"
    elif item_type == "stay":
        item = query_one("SELECT name, area FROM stays WHERE id=?", (item_id,))
        if item:
            bk["item_name"] = f"{item['name']} ({item['area']})"
    elif item_type == "activity":
        item = query_one("SELECT name FROM activities WHERE id=?", (item_id,))
        if item:
            bk["item_name"] = item["name"]

    bk.setdefault("item_name", item_id)

    # Ledger summary for this booking
    ledger = query(
        "SELECT kind, SUM(amount) as total FROM ledger_entries WHERE booking_id=? GROUP BY kind",
        (booking_id,),
    )
    bk["ledger"] = {r["kind"]: r["total"] for r in ledger}

    # Refund info if cancelled
    if bk["status"] in ("cancelled", "replaced"):
        refund_amount = bk["ledger"].get("refund", 0)
        bk["refund_amount"] = refund_amount
        bk["fee_kept"] = bk["price"] - refund_amount

    return bk
