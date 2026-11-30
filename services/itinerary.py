"""
Itinerary service — build day-by-day schedule from active bookings.
Computed on-the-fly. No storage needed.
"""

import logging
from datetime import date, timedelta

from db import query
from helpers import format_inr, date_range, parse_date
from services.trip import get_trip

logger = logging.getLogger("trippilot.itinerary")


def build_itinerary(trip_id: str) -> tuple[list[dict], list[str]]:
    """Build a day-by-day itinerary from active bookings.

    Returns:
        (days: list of day-dicts, warnings: list of warning strings)
    """
    trip = get_trip(trip_id)
    start = parse_date(trip["start_date"])
    end = parse_date(trip["end_date"])

    active_bks = query(
        "SELECT b.*, "
        "  CASE WHEN b.item_type='flight' THEN f.airline || ' ' || f.departure_time || '-' || f.arrival_time "
        "       WHEN b.item_type='stay'    THEN s.name "
        "       WHEN b.item_type='activity' THEN a.name END as item_name, "
        "  CASE WHEN b.item_type='flight' THEN f.departure_time ELSE NULL END as dep_time, "
        "  CASE WHEN b.item_type='activity' THEN a.slot ELSE NULL END as slot, "
        "  CASE WHEN b.item_type='activity' THEN a.duration_hours ELSE NULL END as duration "
        "FROM bookings b "
        "LEFT JOIN flights f ON b.item_id = f.id AND b.item_type='flight' "
        "LEFT JOIN stays s ON b.item_id = s.id AND b.item_type='stay' "
        "LEFT JOIN activities a ON b.item_id = a.id AND b.item_type='activity' "
        "WHERE b.trip_id=? AND b.status='active' "
        "ORDER BY b.date, b.check_in",
        (trip_id,),
    )

    # Group by date
    days_map: dict[str, dict] = {}
    for d in date_range(start, end + timedelta(days=1)):
        days_map[d.isoformat()] = {
            "date": d.isoformat(),
            "day_number": (d - start).days + 1,
            "flights": [],
            "check_in": [],
            "check_out": [],
            "activities": [],
        }

    has_stay_nights: set[str] = set()
    outbound_flights = []
    return_flights = []
    warnings = []
    trip_start = start.isoformat()
    trip_end = end.isoformat()

    for bk in active_bks:
        bk = dict(bk)
        item_type = bk["item_type"]

        if item_type == "flight":
            flight_date = bk["date"]
            if flight_date and flight_date in days_map:
                days_map[flight_date]["flights"].append({
                    "booking_id": bk["id"],
                    "flight_id": bk["item_id"],
                    "name": bk["item_name"] or bk["item_id"],
                    "price": bk["price"],
                    "departure_time": bk["dep_time"],
                })
                if flight_date == trip_start:
                    outbound_flights.append(bk)
                elif flight_date == trip_end or flight_date > trip_start:
                    return_flights.append(bk)
            elif flight_date:
                warnings.append(
                    f"Flight '{bk['item_name'] or bk['item_id']}' on {flight_date} is outside your trip dates ({trip_start} to {trip_end})."
                )

        elif item_type == "stay":
            check_in = bk["check_in"]
            check_out = bk["check_out"]
            if check_in and check_out and (check_in < trip_start or check_out > trip_end):
                warnings.append(
                    f"Stay '{bk['item_name'] or bk['item_id']}' ({check_in} to {check_out}) extends outside your trip dates ({trip_start} to {trip_end})."
                )
            if check_in and check_in in days_map:
                days_map[check_in]["check_in"].append({
                    "booking_id": bk["id"],
                    "stay_id": bk["item_id"],
                    "name": bk["item_name"] or bk["item_id"],
                    "price": bk["price"],
                })
            if check_out and check_out in days_map:
                days_map[check_out]["check_out"].append({
                    "booking_id": bk["id"],
                    "stay_id": bk["item_id"],
                    "name": bk["item_name"] or bk["item_id"],
                })

            # Mark covered nights
            if check_in and check_out:
                ci = parse_date(check_in)
                co = parse_date(check_out)
                for night in date_range(ci, co):
                    has_stay_nights.add(night.isoformat())

        elif item_type == "activity":
            act_date = bk["date"]
            if act_date and act_date in days_map:
                days_map[act_date]["activities"].append({
                    "booking_id": bk["id"],
                    "activity_id": bk["item_id"],
                    "name": bk["item_name"] or bk["item_id"],
                    "price": bk["price"],
                    "slot": bk["slot"],
                    "duration_hours": bk["duration"],
                })
            elif act_date:
                warnings.append(
                    f"Activity '{bk['item_name'] or bk['item_id']}' on {act_date} is outside your trip dates ({trip_start} to {trip_end})."
                )

    days = sorted(days_map.values(), key=lambda d: d["date"])

    # ── Conflict Detection ───────────────────────────────────────────

    for day in days:
        d_str = day["date"]

        # No stay coverage for a night within the trip
        if d_str >= start.isoformat() and d_str < end.isoformat():
            if d_str not in has_stay_nights and not any(
                b["date"] == d_str for b in [dict(b) for b in active_bks if b["item_type"] == "flight"]
            ):
                # Only warn if there's something booked on this day (don't warn for empty days)
                if day["activities"] or day["flights"]:
                    warnings.append(f"No accommodation booked for the night of {d_str}.")

        # Two activities in same slot
        slots_seen: dict[str, list] = {}
        for act in day["activities"]:
            slot = act.get("slot", "?")
            if slot not in slots_seen:
                slots_seen[slot] = []
            slots_seen[slot].append(act["name"])
        for slot, names in slots_seen.items():
            if len(names) > 1 and slot != "evening":  # Allow multiple evening activities loosely
                warnings.append(f"On {d_str}: multiple activities in the same '{slot}' slot: {', '.join(names)}.")

    # Return flight check
    if outbound_flights and not return_flights:
        warnings.append("No return flight booked yet. Consider searching for a flight back.")

    # Activity outside stay dates check
    all_active_bks = list(active_bks)
    stay_bks = [b for b in all_active_bks if b["item_type"] == "stay"]
    act_bks = [b for b in all_active_bks if b["item_type"] == "activity"]

    for act in act_bks:
        act_date = act["date"]
        if act_date and stay_bks:
            covered = any(
                b["check_in"] <= act_date < b["check_out"]
                for b in stay_bks
                if b["check_in"] and b["check_out"]
            )
            if not covered:
                warnings.append(
                    f"Activity '{act['item_name']}' on {act_date} is outside your stay dates. "
                    "You may not have accommodation for that night."
                )

    return days, warnings
