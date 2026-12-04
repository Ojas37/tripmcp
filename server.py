"""
TripPilot MCP Server — the public interface.
Tools are thin wrappers. All logic lives in services/.
"""

import json
import logging
import os
import time
from datetime import datetime
from typing import Annotated, Optional

from fastmcp import FastMCP
from pydantic import Field

from config import CITIES, ErrorCode, PUBLIC_DOMAIN, HOST, PORT, LOG_LEVEL
from db import init_db, is_seeded
from helpers import format_inr, resolve_city
from models import success_response, error_response
from seed import seed_database
from services.ledger import get_budget
from services.trip import TripError, create_trip as svc_create_trip, get_trip, update_trip as svc_update_trip, reset_trip as svc_reset_trip, reset_demo_data as svc_reset_demo_data
from services.search import SearchError, search_flights as svc_search_flights, search_stays as svc_search_stays, search_activities as svc_search_activities, compare_options as svc_compare_options, unsupported_preference_warnings
from services.booking import BookingError, book_item as svc_book_item, cancel_booking as svc_cancel_booking, change_booking as svc_change_booking, get_booking as svc_get_booking, get_all_bookings, shift_trip as svc_shift_trip
from services.email import EmailError, send_confirmation_email as svc_send_confirmation_email
from services.itinerary import build_itinerary
from services.split import split_costs as svc_split_costs, add_traveller as svc_add_traveller, set_traveller_preferences as svc_set_traveller_preferences

# ── Logging ──────────────────────────────────────────────────────────
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
)
logger = logging.getLogger("trippilot.server")

_start_time = time.time()

# ── FastMCP App ──────────────────────────────────────────────────────
mcp = FastMCP(
    name="TripPilot",
    instructions="""
You are connected to TripPilot — a travel booking server for Indian destinations.

RULES (follow strictly):
1. Always call create_trip first before any search or booking.
2. Use IDs from search results when booking. Never invent IDs.
3. Never do arithmetic on prices or budgets yourself — read all numbers from tool responses.
4. After every booking, change, or cancellation, call get_trip_summary to show the user the updated budget.
5. When recommending options, quote the 'reason' field from search results verbatim.
6. All prices are in Indian Rupees (₹). The 'budget' object in every response is the source of truth.
7. If ok=false, read the 'message' and 'next_hint' to decide what to do next.
8. For stays, always provide check_in and check_out dates when calling book_item.
9. For activities, always provide the date when calling book_item.
10. Always book both outbound AND return flights for a round trip.
11. Call describe_capabilities first if you are unsure what cities or date ranges are supported.

WORKFLOW: create_trip → search_flights / search_stays / search_activities → compare_options (optional) → book_item → get_trip_summary
""",
)


# ── Helper: safe tool wrapper ────────────────────────────────────────

def _parse_int(val, field_name: str) -> int:
    """Coerce int/numeric-string to int; reject floats with fractional parts."""
    if isinstance(val, bool):
        raise TripError(ErrorCode.VALIDATION_ERROR, f"'{field_name}' must be a whole number, not a boolean.")
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        if not val.is_integer():
            raise TripError(ErrorCode.VALIDATION_ERROR, f"'{field_name}' must be a whole number of rupees, got {val}.")
        return int(val)
    if isinstance(val, str):
        s = val.strip()
        try:
            return int(s)
        except ValueError:
            raise TripError(ErrorCode.VALIDATION_ERROR, f"'{field_name}' must be a valid integer, got '{val}'.")
    raise TripError(ErrorCode.VALIDATION_ERROR, f"'{field_name}' must be an integer.")


def _parse_bool(val, field_name: str) -> bool:
    """Coerce bool or 'true'/'false' string to bool."""
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("true", "1", "yes"):
            return True
        if low in ("false", "0", "no"):
            return False
    raise TripError(ErrorCode.VALIDATION_ERROR, f"'{field_name}' must be true or false.")


def _parse_str_list(val: str | list[str] | None, field_name: str) -> Optional[list[str]]:
    """Coerce None, list[str], JSON-array string, or comma-separated string to list[str]."""
    if val is None:
        return None
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return []
        if s.startswith("["):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, list):
                    return [str(x).strip() for x in parsed if str(x).strip()]
            except json.JSONDecodeError:
                pass
        return [p.strip() for p in s.split(",") if p.strip()]
    raise TripError(ErrorCode.VALIDATION_ERROR, f"'{field_name}' must be a list of strings or a comma-separated string.")


def _wrap(func, trip_id: Optional[str] = None):
    """Execute func(), catch all errors, return envelope dict."""
    try:
        result = func()
        budget = get_budget(trip_id) if trip_id else None
        return result if isinstance(result, dict) and "ok" in result else result
    except (TripError, SearchError, BookingError, EmailError) as e:
        budget = get_budget(trip_id) if trip_id else None
        return error_response(e.error_code, e.message, budget=budget, next_hint=getattr(e, "next_hint", ""))
    except Exception as e:
        logger.exception(f"Unexpected error in tool call")
        budget = get_budget(trip_id) if trip_id else None
        return error_response(ErrorCode.INTERNAL_ERROR,
                              "An unexpected error occurred. Please try again.",
                              budget=budget)


# ── Tool: health_check ───────────────────────────────────────────────

@mcp.tool()
def health_check() -> dict:
    """Check if the TripPilot server is running and the database is accessible.

    Use this as the first call to verify your connection is working.
    Returns server status, uptime, supported cities, and database health.
    No trip_id required.
    """
    try:
        from db import query
        count = query("SELECT COUNT(*) as cnt FROM trips")[0]["cnt"]
        flight_count = query("SELECT COUNT(*) as cnt FROM flights")[0]["cnt"]
        uptime_s = int(time.time() - _start_time)
        return success_response(
            "TripPilot server is healthy and ready.",
            data={
                "status": "healthy",
                "database": "connected",
                "active_trips": count,
                "flight_records": flight_count,
                "supported_cities": list(CITIES.values()),
                "uptime_seconds": uptime_s,
                "version": "1.0.0",
            },
            next_hint="Call describe_capabilities to learn what this server can do, then call create_trip to start planning.",
        )
    except Exception as e:
        logger.exception("Health check failed")
        return error_response(ErrorCode.INTERNAL_ERROR, f"Database error: {e}")


# ── Tool: describe_capabilities ──────────────────────────────────────

@mcp.tool()
def describe_capabilities() -> dict:
    """Describe what TripPilot can do: workflow, destinations by type, date window, policies, and limitations.

    Call this if you are unsure what this server supports, or to explain policies to the user.
    No trip_id required.
    """
    from config import CITY_CATALOG, seed_start_date, seed_end_date, REFUND_RATE, FLIGHT_CHANGE_FEE_PER_TRAVELLER

    destinations_by_type: dict[str, list[dict]] = {}
    for type_key in ("beach", "hill", "heritage", "spiritual", "nature", "metro"):
        items = [
            {
                "code": info["code"],
                "name": info["name"],
                "description": info["description"],
            }
            for info in CITY_CATALOG.values()
            if info["type"] == type_key
        ]
        if items:
            destinations_by_type[type_key] = items

    return success_response(
        "TripPilot travel booking server capabilities.",
        data={
            "workflow": "create_trip -> search_flights / search_stays / search_activities -> compare_options (optional) -> book_item -> get_trip_summary",
            "destinations_by_type": destinations_by_type,
            "supported_cities": {code: name for code, name in CITIES.items()},
            "date_range": {
                "from": seed_start_date().isoformat(),
                "to": seed_end_date().isoformat(),
                "window_days": 90,
            },
            "policies": {
                "cancellation_refunds": f"Flight {int(REFUND_RATE['flight']*100)}%, Stay {int(REFUND_RATE['stay']*100)}%, Activity {int(REFUND_RATE['activity']*100)}%",
                "change_fees": f"Flight ₹{FLIGHT_CHANGE_FEE_PER_TRAVELLER}/traveller + fare diff; Stay/Activity ₹0",
                "room_rule": "1 room per 2 guests (ceil).",
                "budget_rule": "Integer rupees only. Budget total = spent + remaining.",
            },
            "limitations": {
                "scope": "24 Indian cities only (no international); simulated inventory over a 90-day IST window.",
                "route_scope": "Single origin/destination round-trip (or same-day one-way) per trip_id.",
                "cost_split": "split_costs supports equal splitting only (first traveller assumed payer).",
                "confirmations": "get_confirmation_text returns plain text; send_confirmation_email is optional and works only when enabled (otherwise returns text confirmation).",
            },
        },
        next_hint="Call create_trip to start planning a trip.",
    )


# ── Tool: create_trip ────────────────────────────────────────────────

@mcp.tool()
def create_trip(
    origin: Annotated[str, Field(description="Origin city name or code (e.g. 'Mumbai' or 'BOM')")],
    destination: Annotated[str, Field(description="Destination city name or code (e.g. 'Goa' or 'GOI')")],
    start_date: Annotated[str, Field(description="Trip start date in YYYY-MM-DD format")],
    end_date: Annotated[str, Field(description="Trip end date in YYYY-MM-DD format")],
    budget: Annotated[int | float | str, Field(description="Total trip budget in whole rupees (e.g. 60000)")],
    traveller_count: Annotated[int | float | str, Field(description="Number of travellers (default 1)")] = 1,
    likes: Annotated[str | list[str] | None, Field(description="Preference keywords to favour, e.g. ['beaches', 'culture'] or 'beaches, culture'")] = None,
    dislikes: Annotated[str | list[str] | None, Field(description="Keywords to avoid, e.g. ['early_flights', 'budget'] or 'early_flights'")] = None,
) -> dict:
    """Create a new trip. THIS MUST BE THE FIRST TOOL YOU CALL before any search or booking.

    Returns a trip_id that you must pass to all subsequent tools.
    Also returns a suggested budget split across flights (35%), stays (40%), activities (15%), and buffer (10%).
    The split is guidance only — it is never enforced.

    Preference keywords: beaches, early_flights, culture, nature, water_sports, adventure, food,
    budget, premium, pool, spa, wifi, beachfront.
    """
    def _run():
        b_int = _parse_int(budget, "budget")
        t_int = _parse_int(traveller_count, "traveller_count")
        likes_list = _parse_str_list(likes, "likes")
        dislikes_list = _parse_str_list(dislikes, "dislikes")
        data = svc_create_trip(origin, destination, start_date, end_date, b_int, t_int, likes_list, dislikes_list)
        trip_id = data["trip_id"]
        bud = get_budget(trip_id)
        notes = data.pop("match_notes", [])
        note_prefix = (" ".join(notes) + " ") if notes else ""
        return success_response(
            f"{note_prefix}Trip {trip_id} created from {data['origin']} to {data['destination']}, "
            f"{start_date} to {end_date}, budget {format_inr(b_int)} for {t_int} traveller(s).",
            data=data,
            budget=bud,
            next_hint="Search for flights with search_flights, stays with search_stays, and activities with search_activities.",
        )
    return _wrap(_run)


# ── Tool: update_trip ────────────────────────────────────────────────

@mcp.tool()
def update_trip(
    trip_id: Annotated[str, Field(description="The trip ID returned by create_trip")],
    budget: Annotated[Optional[int | float | str], Field(description="New total budget in rupees")] = None,
    start_date: Annotated[Optional[str], Field(description="New start date YYYY-MM-DD")] = None,
    end_date: Annotated[Optional[str], Field(description="New end date YYYY-MM-DD")] = None,
    likes: Annotated[str | list[str] | None, Field(description="Replace the likes list (list, comma-separated string, or JSON array string)")] = None,
    dislikes: Annotated[str | list[str] | None, Field(description="Replace the dislikes list (list, comma-separated string, or JSON array string)")] = None,
    traveller_count: Annotated[Optional[int | float | str], Field(description="New traveller count; atomically reprices active bookings with no change fee")] = None,
    allow_over_budget: Annotated[bool | str, Field(description="Set to true ONLY if the user explicitly agrees to exceed budget when increasing traveller_count")] = False,
) -> dict:
    """Update a trip's budget, dates, preferences, or traveller_count. Only provide fields you want to change.

    If traveller_count changes and the trip has active bookings, all active bookings are repriced atomically
    (no change fee) and rolled back if any item lacks inventory or exceeds budget.
    If the new budget is below what has already been spent, a warning is returned but the update succeeds.
    Returns the updated trip and the new budget status.
    """
    def _run():
        b_int = _parse_int(budget, "budget") if budget is not None else None
        tc_int = _parse_int(traveller_count, "traveller_count") if traveller_count is not None else None
        allow_ob = _parse_bool(allow_over_budget, "allow_over_budget")
        likes_list = _parse_str_list(likes, "likes")
        dislikes_list = _parse_str_list(dislikes, "dislikes")
        trip, warnings = svc_update_trip(
            trip_id, b_int, start_date, end_date, likes_list, dislikes_list, tc_int, allow_ob
        )
        bud = get_budget(trip_id)
        return success_response(
            f"Trip {trip_id} updated.",
            data=trip,
            budget=bud,
            warnings=warnings,
            next_hint="Continue searching or booking, or call get_trip_summary to review the full trip.",
        )
    return _wrap(_run, trip_id)


# ── Tool: search_flights ─────────────────────────────────────────────

@mcp.tool()
def search_flights(
    trip_id: Annotated[str, Field(description="Your trip ID from create_trip")],
    origin: Annotated[str, Field(description="Departure city name or code")],
    destination: Annotated[str, Field(description="Arrival city name or code")],
    date: Annotated[str, Field(description="Travel date YYYY-MM-DD")],
    sort_by: Annotated[str, Field(description="Sort order: 'score' (default, recommended), 'price', or 'departure_time'")] = "score",
    max_results: Annotated[int | float | str, Field(description="Max results to return (default 5, max 10)")] = 5,
) -> dict:
    """Search available flights between two cities on a given date.

    Returns flights sorted by recommendation score (best match for your budget and preferences first).
    Each result includes: flight ID, airline, times, price per person, total price for all travellers,
    seats available, a 0-100 score, tags (cheapest, best_value, no_early_flight), and a plain-language reason.

    Use the flight 'id' field when calling book_item. Search both outbound AND return directions.
    Does not modify any state.
    """
    def _run():
        mr = max(1, min(10, _parse_int(max_results, "max_results")))
        match_notes: list[str] = []
        flights = svc_search_flights(trip_id, origin, destination, date, sort_by, mr, notes_out=match_notes)
        note_prefix = (" ".join(match_notes) + " ") if match_notes else ""
        trip = get_trip(trip_id)
        bud = get_budget(trip_id)
        warnings = unsupported_preference_warnings(trip["preferences"])
        o_code, d_code = resolve_city(origin), resolve_city(destination)
        if o_code and d_code and {o_code, d_code} != {trip["origin"], trip["destination"]}:
            warnings.append(
                f"Route {o_code}->{d_code} does not match your trip {trip['origin']}<->{trip['destination']}; "
                "flights on other routes cannot be booked under this trip."
            )
        if not flights:
            return success_response(
                f"{note_prefix}No available flights found from {origin} to {destination} on {date}.",
                data={"flights": [], "count": 0},
                budget=bud,
                warnings=warnings,
                next_hint=f"Try a different date or check describe_capabilities for supported cities and date range.",
            )
        return success_response(
            f"{note_prefix}Found {len(flights)} flight(s) from {origin} to {destination} on {date}. "
            f"Sorted by {sort_by}. Best option: {flights[0]['id']} (score {flights[0]['score']}).",
            data={"flights": flights, "count": len(flights)},
            budget=bud,
            warnings=warnings,
            next_hint=f"Use compare_options to compare top flights, or call book_item with the flight id to book.",
        )
    return _wrap(_run, trip_id)


# ── Tool: search_stays ───────────────────────────────────────────────

@mcp.tool()
def search_stays(
    trip_id: Annotated[str, Field(description="Your trip ID")],
    city: Annotated[str, Field(description="City to search for stays")],
    check_in: Annotated[str, Field(description="Check-in date YYYY-MM-DD")],
    check_out: Annotated[str, Field(description="Check-out date YYYY-MM-DD")],
    category: Annotated[Optional[str], Field(description="Filter by category: 'budget', 'mid', or 'premium'")] = None,
    sort_by: Annotated[str, Field(description="Sort: 'score' (default), 'price', or 'rating'")] = "score",
    max_results: Annotated[int | float | str, Field(description="Max results (default 5, max 10)")] = 5,
) -> dict:
    """Search available hotels and stays in a city for given dates.

    Returns options with: total price for the full stay (nights × rooms × price/night),
    area (beachfront, city_centre, near_airport), category, rating, amenities, rooms available,
    score, tags, and a reason. Room rule: 1 room per 2 guests (rounded up).

    Use the stay 'id' when calling book_item. Always provide check_in and check_out when booking.
    Does not modify any state.
    """
    def _run():
        mr = max(1, min(10, _parse_int(max_results, "max_results")))
        match_notes: list[str] = []
        stays = svc_search_stays(trip_id, city, check_in, check_out, category, sort_by, mr, notes_out=match_notes)
        note_prefix = (" ".join(match_notes) + " ") if match_notes else ""
        trip = get_trip(trip_id)
        bud = get_budget(trip_id)
        warnings = unsupported_preference_warnings(trip["preferences"])
        c_code = resolve_city(city)
        if c_code and c_code != trip["destination"]:
            warnings.append(
                f"City {c_code} does not match your trip destination {trip['destination']}; "
                "stays in other cities cannot be booked under this trip."
            )
        if not stays:
            return success_response(
                f"{note_prefix}No available stays found in {city} for {check_in} to {check_out}.",
                data={"stays": [], "count": 0},
                budget=bud,
                warnings=warnings,
                next_hint="Try different dates or a different category filter.",
            )
        return success_response(
            f"{note_prefix}Found {len(stays)} stay(s) in {city} ({check_in} to {check_out}). "
            f"Best option: {stays[0]['name']} at {format_inr(stays[0]['total_price'])} total.",
            data={"stays": stays, "count": len(stays)},
            budget=bud,
            warnings=warnings,
            next_hint="Use compare_options to compare stays, or call book_item with the stay id, check_in, and check_out.",
        )
    return _wrap(_run, trip_id)


# ── Tool: search_activities ──────────────────────────────────────────

@mcp.tool()
def search_activities(
    trip_id: Annotated[str, Field(description="Your trip ID")],
    city: Annotated[str, Field(description="City to search for activities")],
    date: Annotated[Optional[str], Field(description="Specific date to check availability YYYY-MM-DD (optional)")] = None,
    category: Annotated[Optional[str], Field(description="Filter: beach, water_sports, culture, food, nature, adventure, wellness")] = None,
    sort_by: Annotated[str, Field(description="Sort: 'score' (default) or 'price'")] = "score",
    max_results: Annotated[int | float | str, Field(description="Max results (default 8, max 15)")] = 8,
) -> dict:
    """Search available activities and experiences in a city.

    Returns activities with: name, category, price per person, total price for all travellers,
    duration, time slot (morning/afternoon/evening/full_day), spots available, score, and reason.

    Use the activity 'id' when calling book_item. Always provide the date when booking an activity.
    Does not modify any state.
    """
    def _run():
        mr = max(1, min(15, _parse_int(max_results, "max_results")))
        match_notes: list[str] = []
        activities = svc_search_activities(trip_id, city, date, category, sort_by, mr, notes_out=match_notes)
        note_prefix = (" ".join(match_notes) + " ") if match_notes else ""
        trip = get_trip(trip_id)
        bud = get_budget(trip_id)
        warnings = unsupported_preference_warnings(trip["preferences"])
        c_code = resolve_city(city)
        if c_code and c_code != trip["destination"]:
            warnings.append(
                f"City {c_code} does not match your trip destination {trip['destination']}; "
                "activities in other cities cannot be booked under this trip."
            )
        if not activities:
            return success_response(
                f"{note_prefix}No activities found in {city}" + (f" in category '{category}'" if category else "") + ".",
                data={"activities": [], "count": 0},
                budget=bud,
                warnings=warnings,
                next_hint="Try a different category or city.",
            )
        return success_response(
            f"{note_prefix}Found {len(activities)} activit{'y' if len(activities)==1 else 'ies'} in {city}.",
            data={"activities": activities, "count": len(activities)},
            budget=bud,
            warnings=warnings,
            next_hint="Call book_item with the activity id and date to book, or use compare_options to compare.",
        )
    return _wrap(_run, trip_id)


# ── Tool: compare_options ────────────────────────────────────────────

@mcp.tool()
def compare_options(
    trip_id: Annotated[str, Field(description="Your trip ID")],
    item_ids: Annotated[str | list[str] | None, Field(description="2 to 4 item IDs from search results to compare (list, comma-separated string, or JSON array string)")] = None,
) -> dict:
    """Compare 2 to 4 flights, stays, or activities side by side.

    All items must be the same type. Returns: price range, winner for each criterion
    (cheapest, best_value, best_rated, best_time), and an overall recommendation with reasoning.
    Use IDs from search results only. Does not modify any state.
    """
    def _run():
        ids = _parse_str_list(item_ids, "item_ids") or []
        result = svc_compare_options(trip_id, ids)
        bud = get_budget(trip_id)
        return success_response(
            f"Compared {len(ids)} {result['item_type']}(s). Recommendation: {result['recommendation']}.",
            data=result,
            budget=bud,
            next_hint=f"Call book_item with '{result['recommendation']}' to book the recommended option.",
        )
    return _wrap(_run, trip_id)


# ── Tool: book_item ──────────────────────────────────────────────────

@mcp.tool()
def book_item(
    trip_id: Annotated[str, Field(description="Your trip ID")],
    item_id: Annotated[str, Field(description="Flight (FL-...), stay (ST-...), or activity (AC-...) ID from search results")],
    check_in: Annotated[Optional[str], Field(description="REQUIRED for stays: check-in date YYYY-MM-DD")] = None,
    check_out: Annotated[Optional[str], Field(description="REQUIRED for stays: check-out date YYYY-MM-DD")] = None,
    date: Annotated[Optional[str], Field(description="REQUIRED for activities: the activity date YYYY-MM-DD. Optional for flights (uses flight's scheduled date)")] = None,
    allow_over_budget: Annotated[bool | str, Field(description="Set to true ONLY if the user explicitly agrees to exceed the budget")] = False,
) -> dict:
    """Book one flight, stay, or activity into a trip.

    IMPORTANT:
    - Use the item ID from search results. Never invent IDs.
    - For stays: provide check_in AND check_out dates.
    - For activities: provide the date.
    - Checks availability and budget before booking. Returns the booking ID and updated budget.
    - If over budget: returns OVER_BUDGET error with exact shortfall. Only pass allow_over_budget=true
      if the user explicitly agrees to exceed their budget.
    - If already booked: returns ALREADY_ACTIVE error.

    Call get_trip_summary after booking to show the user the updated state.
    This tool modifies state: decrements inventory and charges the ledger.
    """
    def _run():
        aob = _parse_bool(allow_over_budget, "allow_over_budget")
        bk = svc_book_item(trip_id, item_id, check_in, check_out, date, aob)
        bud = get_budget(trip_id)
        return success_response(
            f"Booked {bk.get('item_name', item_id)} (booking ID: {bk['id']}) for {format_inr(bk['price'])}.",
            data=bk,
            budget=bud,
            next_hint="Call get_trip_summary to see the full trip and updated budget, or continue booking other items.",
        )
    return _wrap(_run, trip_id)


# ── Tool: change_booking ─────────────────────────────────────────────

@mcp.tool()
def change_booking(
    trip_id: Annotated[str, Field(description="Your trip ID")],
    booking_id: Annotated[str, Field(description="The active booking ID to change (e.g. BK-0001)")],
    new_item_id: Annotated[Optional[str], Field(description="New flight/stay/activity ID to swap to (from search results). Must be the same type as the original booking.")] = None,
    new_date: Annotated[Optional[str], Field(description="New date for flights or activities YYYY-MM-DD")] = None,
    new_check_in: Annotated[Optional[str], Field(description="New check-in date for stays YYYY-MM-DD")] = None,
    new_check_out: Annotated[Optional[str], Field(description="New check-out date for stays YYYY-MM-DD")] = None,
    allow_over_budget: Annotated[bool | str, Field(description="Set to true only if user agrees to exceed budget")] = False,
) -> dict:
    """Change an existing active booking: swap to a different item or move dates.

    This is ATOMIC: old booking is refunded, new item is charged, change fee applied — all in one transaction.
    If anything fails, nothing changes.

    Change fees:
    - Flights: ₹500 per traveller (flat fee) plus any fare difference
    - Stays: No fee, only price difference
    - Activities: No fee

    Old booking status becomes 'replaced'. New booking is 'active' with a new booking ID.
    Call get_trip_summary after to see the updated budget.
    This tool modifies state.
    """
    def _run():
        aob = _parse_bool(allow_over_budget, "allow_over_budget")
        result = svc_change_booking(trip_id, booking_id, new_item_id, new_date, new_check_in, new_check_out, aob)
        bud = get_budget(trip_id)
        return success_response(
            result["message"],
            data=result,
            budget=bud,
            next_hint="Call get_trip_summary to review the updated trip and confirm the budget is reconciled.",
        )
    return _wrap(_run, trip_id)


# ── Tool: cancel_booking ─────────────────────────────────────────────

@mcp.tool()
def cancel_booking(
    trip_id: Annotated[str, Field(description="Your trip ID")],
    booking_id: Annotated[str, Field(description="The booking ID to cancel (e.g. BK-0002)")],
) -> dict:
    """Cancel an active booking and process a refund according to cancellation policy.

    Refund rates:
    - Flights: 80% of fare refunded
    - Stays: 90% of total refunded
    - Activities: 100% refunded (full refund)

    Safe to call twice — returns ALREADY_CANCELLED with no ledger effect if already cancelled.
    Inventory is released immediately. Call get_trip_summary after to verify the updated budget.
    This tool modifies state.
    """
    def _run():
        result = svc_cancel_booking(trip_id, booking_id)
        bud = get_budget(trip_id)
        return success_response(
            result["message"],
            data=result,
            budget=bud,
            next_hint="Call get_trip_summary to show the user the final budget with the refund applied.",
        )
    return _wrap(_run, trip_id)


# ── Tool: get_booking ────────────────────────────────────────────────

@mcp.tool()
def get_booking(
    trip_id: Annotated[str, Field(description="Your trip ID")],
    booking_id: Annotated[str, Field(description="The booking ID (e.g. BK-0001)")],
) -> dict:
    """Get the full details of one booking: item info, price, status, refund, and ledger entries.

    Use this to check a specific booking's status without fetching the entire trip summary.
    Does not modify state.
    """
    def _run():
        bk = svc_get_booking(trip_id, booking_id)
        bud = get_budget(trip_id)
        return success_response(
            f"Booking {booking_id}: {bk.get('item_name', bk['item_id'])} — status: {bk['status']}, price: {format_inr(bk['price'])}.",
            data=bk,
            budget=bud,
            next_hint="Call cancel_booking to cancel, or change_booking to modify this booking.",
        )
    return _wrap(_run, trip_id)


# ── Tool: get_budget_status ──────────────────────────────────────────

@mcp.tool()
def get_budget_status(
    trip_id: Annotated[str, Field(description="Your trip ID")],
) -> dict:
    """Get the current budget status for a trip: total, spent, remaining, and reconciliation check.

    Faster than get_trip_summary when you only need to check the money.
    Returns the reconciliation equation (e.g. '₹60,000 = ₹41,300 spent + ₹18,700 remaining').
    Does not modify state.
    """
    def _run():
        bud = get_budget(trip_id)
        if bud is None:
            raise TripError(
                ErrorCode.NOT_FOUND,
                f"Trip '{trip_id}' not found.",
                next_hint="Call create_trip first to start a trip and get a valid trip_id.",
            )
        return success_response(
            f"Budget: {bud.reconciliation}. {'⚠ OVER BUDGET' if bud.over_budget else '✓ Within budget'}. "
            f"Reconciliation: {'✓ Balanced' if bud.balanced else '⚠ IMBALANCE DETECTED'}.",
            data=None,
            budget=bud,
            next_hint="Call get_trip_summary for the full breakdown." if bud.balanced
            else "ALERT: Budget reconciliation failed — contact support.",
        )
    return _wrap(_run, trip_id)


# ── Tool: get_trip_summary ───────────────────────────────────────────

@mcp.tool()
def get_trip_summary(
    trip_id: Annotated[str, Field(description="Your trip ID")],
) -> dict:
    """Get the complete trip summary: trip details, all bookings, itinerary, and full budget reconciliation.

    CALL THIS after every booking, change, or cancellation to show the user the current state.
    Returns:
    - Trip details (origin, destination, dates, travellers)
    - Active bookings with item names and prices
    - Cancelled bookings with refund amounts
    - Day-by-day itinerary
    - Budget reconciliation: total = spent + remaining (always exact)
    - Any warnings (over budget, missing return flight, itinerary conflicts)

    Does not modify state.
    """
    def _run():
        trip = get_trip(trip_id)
        active, inactive = get_all_bookings(trip_id)
        days, it_warnings = build_itinerary(trip_id)
        bud = get_budget(trip_id)

        warnings = []
        if bud and bud.over_budget:
            warnings.append(f"Trip is over budget by {format_inr(bud.spent - bud.total)}.")
        if bud and not bud.balanced:
            warnings.append("⚠ BUDGET RECONCILIATION FAILED — contact support.")
        warnings.extend(it_warnings)

        compact_inactive = [
            {
                "id": b["id"],
                "type": b["item_type"],
                "name": b.get("item_name", b["item_id"]),
                "price": b["price"],
                "refund": b.get("refund_amount", 0),
                "fee": b.get("fee_kept", 0) + b.get("ledger", {}).get("fee", 0),
            }
            for b in inactive
        ]

        from db import query
        ledger_totals_rows = query(
            "SELECT kind, COUNT(*) AS cnt, COALESCE(SUM(amount), 0) AS total "
            "FROM ledger_entries WHERE trip_id=? GROUP BY kind",
            (trip_id,),
        )
        totals = {"charges": 0, "refunds": 0, "fees": 0}
        total_entries = 0
        for r in ledger_totals_rows:
            total_entries += r["cnt"]
            if r["kind"] == "charge":
                totals["charges"] = r["total"]
            elif r["kind"] == "refund":
                totals["refunds"] = r["total"]
            elif r["kind"] == "fee":
                totals["fees"] = r["total"]

        recent_rows = query(
            "SELECT id, booking_id, kind, amount, note FROM ledger_entries "
            "WHERE trip_id=? ORDER BY id DESC LIMIT 15",
            (trip_id,),
        )
        recent_entries = [dict(r) for r in reversed(recent_rows)]

        data = {
            "trip": trip,
            "active_bookings": active,
            "cancelled_or_replaced_bookings": compact_inactive,
            "ledger_summary": {
                "entries": recent_entries,
                "total_entries": total_entries,
                "totals": totals,
                "note": (
                    f"Showing last {len(recent_entries)} of {total_entries} ledger entries. "
                    "Use get_booking(trip_id, booking_id) to inspect a specific booking's ledger entries."
                ),
            },
            "itinerary": days,
            "booking_counts": {
                "active": len(active),
                "cancelled_or_replaced": len(inactive),
            },
        }

        spent_items = sum(b["price"] for b in active)
        message = (
            f"Trip {trip_id}: {len(active)} active booking(s), total {format_inr(spent_items)} committed. "
            f"{bud.reconciliation if bud else 'No budget info.'}. "
            f"{'⚠ IMBALANCE' if bud and not bud.balanced else '✓ Balanced'}."
        )
        return success_response(message, data=data, budget=bud, warnings=warnings,
                                next_hint="Everything looks good. The user can ask for more bookings, changes, or cancellations.")
    return _wrap(_run, trip_id)


# ── Tool: get_itinerary ──────────────────────────────────────────────

@mcp.tool()
def get_itinerary(
    trip_id: Annotated[str, Field(description="Your trip ID")],
) -> dict:
    """Get the day-by-day itinerary built from all active bookings.

    Each day shows: flights, hotel check-in/check-out events, and activities in time order.
    Warnings flag problems: activity outside stay dates, two activities in same slot, missing return flight.
    Does not modify state.
    """
    def _run():
        days, warnings = build_itinerary(trip_id)
        bud = get_budget(trip_id)
        active_days = [d for d in days if d["flights"] or d["check_in"] or d["check_out"] or d["activities"]]
        return success_response(
            f"Itinerary for trip {trip_id}: {len(active_days)} day(s) with bookings.",
            data={"days": days, "active_days": len(active_days)},
            budget=bud,
            warnings=warnings,
            next_hint="Check warnings for any conflicts. Use get_trip_summary for the full summary with budget.",
        )
    return _wrap(_run, trip_id)


# ── Tool: shift_trip ─────────────────────────────────────────────────

@mcp.tool()
def shift_trip(
    trip_id: Annotated[str, Field(description="Your trip ID")],
    days: Annotated[int | float | str, Field(description="Number of days to shift the trip (e.g. 1 to move one day later, -1 for one day earlier)")],
    allow_over_budget: Annotated[bool | str, Field(description="Set to true only if user agrees to exceed budget")] = False,
) -> dict:
    """Atomically move the entire trip (trip dates + all active flights, stays, and activities) by N days.

    Use this when the user asks to 'move everything one day later' or shift the whole trip.
    Applies the standard change-fee policy (₹500/traveller per flight, ₹0 for stays/activities).
    If ANY booking cannot be moved (sold out, outside 120-day window, or over budget), everything rolls back.
    This tool modifies state.
    """
    def _run():
        d_int = _parse_int(days, "days")
        aob = _parse_bool(allow_over_budget, "allow_over_budget")
        res = svc_shift_trip(trip_id, d_int, aob)
        bud = get_budget(trip_id)
        return success_response(
            f"Trip {trip_id} shifted by {d_int} day(s) to {res['new_start_date']} - {res['new_end_date']}. "
            f"Moved {len(res['moved_bookings'])} booking(s).",
            data=res,
            budget=bud,
            warnings=res.get("warnings", []),
            next_hint="Call get_trip_summary to review the updated itinerary and budget.",
        )
    return _wrap(_run, trip_id)


# ── Tool: reset_trip ─────────────────────────────────────────────────

@mcp.tool()
def reset_trip(
    trip_id: Annotated[str, Field(description="The trip ID to reset. Only this trip is affected — other trips and the database are untouched.")],
) -> dict:
    """Reset a single trip for a fresh demo: cancels all bookings, clears the ledger, restores inventory.

    IMPORTANT: Only resets THIS trip. Other trips are completely unaffected.
    Use this to start a fresh demo without deleting the trip itself.
    This tool modifies state.
    """
    def _run():
        svc_reset_trip(trip_id)
        bud = get_budget(trip_id)
        return success_response(
            f"Trip {trip_id} has been reset. All bookings cancelled, ledger cleared, inventory restored.",
            data={"trip_id": trip_id},
            budget=bud,
            next_hint="Call search_flights, search_stays, and search_activities to start fresh bookings.",
        )
    return _wrap(_run, trip_id)


# ── Tool: reset_demo_data ────────────────────────────────────────────

@mcp.tool()
def reset_demo_data() -> dict:
    """FOR TESTING ONLY: Restore the full seed state (restores all inventory and deletes all trips).

    WARNING: This wipes all trips across the entire server. In a shared/live session with other users,
    prefer reset_trip(trip_id) instead.
    """
    def _run():
        svc_reset_demo_data()
        return success_response(
            "Full demo database restored to initial seed state (all trips cleared, full inventory restored).",
            data={"reset": "full"},
            next_hint="Call create_trip to start a fresh trip.",
        )
    return _wrap(_run)


# ── P1 Tool: add_traveller ───────────────────────────────────────────

@mcp.tool()
def add_traveller(
    trip_id: Annotated[str, Field(description="Your trip ID")],
    name: Annotated[str, Field(description="Traveller's name")],
    likes: Annotated[str | list[str] | None, Field(description="This traveller's preference keywords (list, comma-separated string, or JSON array string)")] = None,
    dislikes: Annotated[str | list[str] | None, Field(description="Keywords this traveller dislikes (list, comma-separated string, or JSON array string)")] = None,
) -> dict:
    """Add a named traveller to a trip with their own preferences.

    P1 stretch feature. Used for group trips where travellers have different preferences.
    Returns the traveller ID. Use split_costs to calculate per-person amounts.
    This tool modifies state.
    """
    def _run():
        likes_list = _parse_str_list(likes, "likes")
        dislikes_list = _parse_str_list(dislikes, "dislikes")
        result = svc_add_traveller(trip_id, name, likes_list, dislikes_list)
        trip = get_trip(trip_id)
        bud = get_budget(trip_id)
        from db import query_one
        reg_cnt = query_one("SELECT COUNT(*) AS cnt FROM travellers WHERE trip_id=?", (trip_id,))["cnt"]
        warnings = []
        if reg_cnt > trip["traveller_count"]:
            warnings.append(
                f"{reg_cnt} travellers are registered, exceeding trip.traveller_count ({trip['traveller_count']}). "
                f"Call update_trip(trip_id='{trip_id}', traveller_count={reg_cnt}) to update booking headcount and reprice active bookings."
            )
        return success_response(
            f"Traveller '{name}' added to trip {trip_id} as {result['traveller_id']}.",
            data=result,
            budget=bud,
            warnings=warnings,
            next_hint="Add more travellers or call split_costs to calculate cost splitting.",
        )
    return _wrap(_run, trip_id)


# ── P1 Tool: set_traveller_preferences ───────────────────────────────

@mcp.tool()
def set_traveller_preferences(
    trip_id: Annotated[str, Field(description="Your trip ID")],
    traveller_id: Annotated[str, Field(description="The traveller ID returned by add_traveller")],
    likes: Annotated[str | list[str] | None, Field(description="Replace likes list (list, comma-separated string, or JSON array string)")] = None,
    dislikes: Annotated[str | list[str] | None, Field(description="Replace dislikes list (list, comma-separated string, or JSON array string)")] = None,
) -> dict:
    """Set or update an individual traveller's likes and dislikes.

    Search results will include a 'group_fit' field showing which travellers an option fits or conflicts with.
    This tool modifies state.
    """
    def _run():
        likes_list = _parse_str_list(likes, "likes")
        dislikes_list = _parse_str_list(dislikes, "dislikes")
        result = svc_set_traveller_preferences(trip_id, traveller_id, likes_list, dislikes_list)
        bud = get_budget(trip_id)
        return success_response(
            f"Preferences updated for traveller {result['name']} ({traveller_id}).",
            data=result,
            budget=bud,
            next_hint="Run search_flights, search_stays, or search_activities to see group_fit.",
        )
    return _wrap(_run, trip_id)


# ── P1 Tool: split_costs ─────────────────────────────────────────────

@mcp.tool()
def split_costs(
    trip_id: Annotated[str, Field(description="Your trip ID")],
    method: Annotated[str, Field(description="Split method: 'equal' (default) splits evenly among all travellers")] = "equal",
) -> dict:
    """Calculate how trip costs split among registered travellers.

    P1 stretch feature. Add travellers first with add_traveller.
    Returns per-person share, net balances, and the minimum list of money transfers needed.
    Rounding remainder goes to the first traveller. Does not modify state.
    """
    def _run():
        result = svc_split_costs(trip_id, method)
        bud = get_budget(trip_id)
        return success_response(
            result.get("summary", "Cost split calculated."),
            data=result,
            budget=bud,
            next_hint="Read out each transfer to tell the user who owes whom.",
        )
    return _wrap(_run, trip_id)


# ── P2 Tool: get_confirmation_text ───────────────────────────────────

@mcp.tool()
def get_confirmation_text(
    trip_id: Annotated[str, Field(description="Your trip ID")],
    booking_id: Annotated[str, Field(description="The booking ID to generate a confirmation for")],
) -> dict:
    """Get a formatted booking confirmation as plain text. Does NOT send any email.

    P2 optional feature. Returns a human-readable confirmation message you can read out or display.
    Does not modify state.
    """
    def _run():
        bk = svc_get_booking(trip_id, booking_id)
        trip = get_trip(trip_id)
        bud = get_budget(trip_id)

        item_name = bk.get("item_name", bk["item_id"])
        status_emoji = "✓" if bk["status"] == "active" else "✗"

        lines = [
            "═══════════════════════════════════════",
            "       TRIPPILOT BOOKING CONFIRMATION",
            "═══════════════════════════════════════",
            f"Booking ID   : {bk['id']}",
            f"Status       : {status_emoji} {bk['status'].upper()}",
            f"Item         : {item_name}",
            f"Type         : {bk['item_type'].title()}",
            f"Trip         : {trip['origin']} to {trip['destination']}",
            f"Travellers   : {bk['traveller_count']}",
            f"Amount Paid  : {format_inr(bk['price'])}",
        ]
        if bk["item_type"] == "stay" and bk.get("check_in"):
            lines.append(f"Check-in     : {bk['check_in']}")
            lines.append(f"Check-out    : {bk['check_out']}")
        if bk.get("date"):
            lines.append(f"Date         : {bk['date']}")
        if bk["status"] == "cancelled":
            lines.append(f"Refund       : {format_inr(bk.get('refund_amount', 0))}")
        lines.append("═══════════════════════════════════════")
        lines.append("Note: This is a simulated booking. No real payment processed.")

        confirmation_text = "\n".join(lines)
        return success_response(
            f"Confirmation for booking {booking_id}.",
            data={"booking_id": booking_id, "confirmation_text": confirmation_text},
            budget=bud,
            next_hint="Read the confirmation text to the user.",
        )
    return _wrap(_run, trip_id)


# ── Optional Tool: send_confirmation_email ───────────────────────────

@mcp.tool()
def send_confirmation_email(
    trip_id: Annotated[str, Field(description="Your trip ID")],
    to_email: Annotated[str, Field(description="Recipient email address explicitly provided by the user")],
    booking_id: Annotated[Optional[str], Field(description="Optional booking ID; if omitted, sends whole-trip confirmation")] = None,
) -> dict:
    """Send a fixed-format confirmation email for one booking or the whole trip.

    Use ONLY when the user explicitly asks for an emailed confirmation and has given an email address.
    Ask for the email address if missing; NEVER invent or guess an address.
    Sends a fixed-format confirmation only (no free-text caller content).
    Falls back to returning the plain-text confirmation if email is disabled or fails.
    """
    def _run():
        res = svc_send_confirmation_email(trip_id, to_email, booking_id)
        bud = get_budget(trip_id)
        if not res["ok"]:
            from models import ResponseEnvelope
            return ResponseEnvelope(
                ok=False,
                message=res["message"],
                data=res.get("data"),
                budget=bud,
                warnings=[],
                next_hint=res.get("next_hint", "Use get_confirmation_text to view the confirmation in chat."),
                error_code=res.get("error_code", ErrorCode.EMAIL_FAILED),
            ).model_dump()
        return success_response(
            res["message"],
            data=res["data"],
            budget=bud,
            next_hint="Confirm to the user using the masked email address, or share the confirmation text.",
        )
    return _wrap(_run, trip_id)


# ── Startup ──────────────────────────────────────────────────────────

def startup():
    """Initialize DB, seed data if empty (or reset if AUTO_RESET_ON_BOOT=true), migrate catalog, and extend flight window."""
    from seed import extend_flight_window_if_needed, migrate_catalog_if_needed

    init_db()
    auto_reset = os.getenv("AUTO_RESET_ON_BOOT", "false").strip().lower() in ("1", "true", "yes")
    if auto_reset and is_seeded():
        logger.info("AUTO_RESET_ON_BOOT=true — wiping trips and reseeding...")
        svc_reset_demo_data()
    elif not is_seeded():
        logger.info("Database empty — seeding data...")
        seed_database()
    else:
        migrate_catalog_if_needed()
        extend_flight_window_if_needed(min_days_ahead=45)
    logger.info("TripPilot server ready.")


# ── Health HTTP endpoint (for uptime pingers) ─────────────────────────

@mcp.custom_route("/health", methods=["GET"])
async def health_http(request):
    """Plain HTTP /health endpoint for uptime monitoring. Fast, lightweight check."""
    from starlette.responses import JSONResponse
    try:
        from db import query_one
        row = query_one("SELECT 1 AS ok")
        seeded = query_one("SELECT 1 AS s FROM flights LIMIT 1") is not None
        return JSONResponse({"status": "healthy", "db": bool(row), "seeded": seeded})
    except Exception as e:
        return JSONResponse({"status": "error", "detail": str(e)}, status_code=500)


# ── Entry point ──────────────────────────────────────────────────────

class _McpTrailingSlashMiddleware:
    """Normalize /mcp/ to /mcp so clients never hit a 307 http redirect."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("path") == "/mcp/":
            scope = dict(scope, path="/mcp")
        await self.app(scope, receive, send)


def build_allowed_hosts(public_domain_env: str) -> list[str]:
    """Parse comma-separated PUBLIC_DOMAIN plus platform default hostnames."""
    hosts = ["localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*"]
    candidates = [d.strip() for d in public_domain_env.split(",") if d.strip()]
    for env_key in ("RENDER_EXTERNAL_HOSTNAME", "RAILWAY_PUBLIC_DOMAIN"):
        val = os.getenv(env_key, "").strip()
        if val:
            candidates.append(val)
    fly_app = os.getenv("FLY_APP_NAME", "").strip()
    if fly_app:
        candidates.append(f"{fly_app}.fly.dev")
    for d in candidates:
        if d not in hosts:
            hosts.append(d)
        if f"{d}:*" not in hosts:
            hosts.append(f"{d}:*")
    return hosts


if __name__ == "__main__":
    from starlette.middleware import Middleware
    from starlette.middleware.cors import CORSMiddleware

    startup()

    # IMPORTANT: Run exactly ONE worker/process.
    # TripPilot uses thread-local SQLite connections and a process-local _write_lock
    # (db.py); multiple worker processes would bypass _write_lock and race on SQLite writes.
    run_kwargs = {
        "transport": "streamable-http",
        "host": HOST,
        "port": PORT,
        "log_level": LOG_LEVEL,
        "stateless_http": True,
        "json_response": True,
        "uvicorn_config": {
            "proxy_headers": True,
            "forwarded_allow_ips": "*",
            "workers": 1,
        },
        "middleware": [
            Middleware(_McpTrailingSlashMiddleware),
            Middleware(
                CORSMiddleware,
                allow_origins=["*"],
                allow_methods=["GET", "POST", "OPTIONS", "DELETE"],
                allow_headers=["*"],
            ),
        ],
    }

    if PUBLIC_DOMAIN:
        allowed = build_allowed_hosts(PUBLIC_DOMAIN)
        logger.info(f"Configuring allowed_hosts for public domain(s): {allowed}")
        run_kwargs["allowed_hosts"] = allowed
    else:
        run_kwargs["host_origin_protection"] = False

    mcp.run(**run_kwargs)
