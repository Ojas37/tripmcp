"""
Search service — flight, stay, activity search with scoring and recommendations.
Scoring is deterministic Python — no LLM required.
"""

import json
import logging
import math
from typing import Optional

from config import (
    CITIES, SCORING_WEIGHTS, BUDGET_SPLIT, ErrorCode,
    EARLY_FLIGHT_CUTOFF, ACTIVITY_CATEGORIES,
)
from db import query, query_one
from helpers import (
    resolve_city, resolve_city_with_info, format_unsupported_destination_error,
    city_display, format_inr,
    rooms_needed, nights_between, validate_date_in_seed_range,
)
from services.trip import get_trip, TripError

logger = logging.getLogger("trippilot.search")


class SearchError(Exception):
    def __init__(self, error_code: str, message: str, next_hint: str = ""):
        self.error_code = error_code
        self.message = message
        self.next_hint = next_hint
        super().__init__(message)


# ── Score helpers ────────────────────────────────────────────────────

def _price_score(total_price: int, budget_share: int) -> int:
    """Score 0–100 based on how well price fits the budget share."""
    if budget_share <= 0:
        return 50
    ratio = total_price / budget_share
    if ratio <= 0.5:
        return 100
    if ratio <= 0.8:
        return 85
    if ratio <= 1.0:
        return 65
    if ratio <= 1.2:
        return 35
    return 10


def _preference_score(item_attrs: dict, likes: list, dislikes: list) -> int:
    """Score 0–100 based on matching trip preferences."""
    score = 50  # Neutral baseline
    for like in likes:
        if _attr_matches(item_attrs, like):
            score = min(100, score + 20)
    for dislike in dislikes:
        if _attr_matches(item_attrs, dislike):
            score = max(0, score - 30)
    return score


KNOWN_PREFERENCE_KEYWORDS = {
    "early_flights", "red_eye", "beach", "beaches", "beachfront",
    "pool", "spa", "culture", "cultural", "nature", "water_sports",
    "adventure", "food", "wellness", "budget", "premium", "luxury",
    "wifi", "near_airport", "city_centre",
}


def unsupported_preference_warnings(prefs: dict) -> list[str]:
    """Return warnings for preference keywords that TripPilot cannot filter/score on."""
    raw = (prefs.get("likes") or []) + (prefs.get("dislikes") or [])
    unsupported = []
    for kw in raw:
        norm = str(kw).strip().lower().replace(" ", "_").replace("-", "_")
        if norm and norm not in KNOWN_PREFERENCE_KEYWORDS:
            unsupported.append(str(kw).strip())
    if not unsupported:
        return []
    return [
        f"Unsupported preference(s) ignored by automated scoring: {', '.join(unsupported)}. "
        "Supported keywords include beaches, beachfront, pool, spa, wifi, near_airport, city_centre, "
        "culture, nature, water_sports, adventure, food, wellness, budget, premium, early_flights, red_eye."
    ]


def _attr_matches(attrs: dict, keyword: str) -> bool:
    """Check if an item's attributes match a preference keyword."""
    kw = keyword.lower().replace(" ", "_").replace("-", "_")

    # Flight-specific
    if kw == "early_flights":
        dep = attrs.get("departure_time", "12:00")
        return dep < EARLY_FLIGHT_CUTOFF
    if kw == "red_eye":
        return "red_eye" in [t.lower() for t in attrs.get("tags", [])]

    # Area/amenity matching
    area = attrs.get("area", "").lower()
    category = attrs.get("category", "").lower()
    amenities = [a.lower() for a in attrs.get("amenities", [])]
    tags = [t.lower() for t in attrs.get("tags", [])]

    if kw in ("beach", "beaches", "beachfront"):
        return area == "beachfront" or "beach" in category or "beach_access" in amenities
    if kw == "near_airport":
        return area == "near_airport"
    if kw == "city_centre":
        return area == "city_centre"
    if kw == "pool":
        return "pool" in amenities
    if kw == "spa":
        return "spa" in amenities
    if kw in ("culture", "cultural"):
        return category in ("culture",) or "heritage_building" in amenities
    if kw == "nature":
        return category == "nature"
    if kw in ("water_sports", "water sports"):
        return category == "water_sports"
    if kw == "adventure":
        return category == "adventure"
    if kw == "food":
        return category == "food"
    if kw == "wellness":
        return category == "wellness"
    if kw == "budget":
        return attrs.get("category") == "budget" or "cheapest" in tags
    if kw in ("premium", "luxury"):
        return attrs.get("category") == "premium"
    if kw == "wifi":
        return "wifi" in amenities

    # Generic substring match against all string values
    all_text = " ".join(str(v).lower() for v in attrs.values() if isinstance(v, (str, list)))
    return kw in all_text


def _convenience_score_flight(dep_time: str, dislikes: list) -> int:
    """Score flight convenience based on time."""
    h = int(dep_time.split(":")[0])
    if h < 6:    # Red-eye / super early
        base = 20
    elif h < 8:  # Early morning
        base = 40
    elif h < 10: # Reasonable morning
        base = 65
    elif h < 15: # Mid-day
        base = 85
    elif h < 19: # Afternoon / early evening
        base = 75
    else:        # Late evening
        base = 55

    # Penalise if user dislikes early flights and this is early
    if any("early" in d.lower() for d in dislikes) and h < 8:
        base = max(0, base - 30)

    return base


def _group_fit(trip_id: str, attrs: dict) -> str:
    """Evaluate how an item fits individual travellers' preferences."""
    travellers = query("SELECT name, preferences FROM travellers WHERE trip_id=?", (trip_id,))
    if not travellers:
        return "Group preferences not set (using trip-level preferences)."

    conflicts = []
    fits = 0
    for t in travellers:
        prefs = json.loads(t["preferences"] or "{}")
        dislikes = prefs.get("dislikes", [])
        hit = [d for d in dislikes if _attr_matches(attrs, d)]
        if hit:
            conflicts.append(f"{t['name']} (dislikes {', '.join(hit)})")
        else:
            fits += 1

    total = len(travellers)
    if not conflicts:
        return f"Fits all {total} traveller(s)."
    return f"Fits {fits} of {total}; conflicts with {', '.join(conflicts)}."


def _rating_score(rating: float) -> int:
    """Convert 1–5 rating to 0–100 score."""
    return int(((rating - 1) / 4) * 100)


def _compute_flight_score(flight: dict, budget_share: int, prefs: dict) -> int:
    w = SCORING_WEIGHTS["flight"]
    attrs = {
        "departure_time": flight["departure_time"],
        "tags": json.loads(flight.get("tags", "[]")),
    }
    ps = _price_score(flight["total_price"], budget_share)
    pref = _preference_score(attrs, prefs.get("likes", []), prefs.get("dislikes", []))
    conv = _convenience_score_flight(flight["departure_time"], prefs.get("dislikes", []))
    return int(w["price"] * ps + w["preference"] * pref + w["convenience"] * conv)


def _compute_stay_score(stay: dict, budget_share: int, prefs: dict) -> int:
    w = SCORING_WEIGHTS["stay"]
    amenities = json.loads(stay.get("amenities", "[]"))
    attrs = {
        "area": stay["area"],
        "category": stay["category"],
        "amenities": amenities,
        "tags": [],
    }
    ps = _price_score(stay["total_price"], budget_share)
    pref = _preference_score(attrs, prefs.get("likes", []), prefs.get("dislikes", []))
    rat = _rating_score(stay["rating"])
    # Convenience: beachfront costs more but saves travel
    conv = 70 if stay["area"] == "beachfront" else (60 if stay["area"] == "city_centre" else 40)
    return int(w["price"] * ps + w["preference"] * pref + w["rating"] * rat + w["convenience"] * conv)


def _compute_activity_score(activity: dict, budget_share: int, prefs: dict) -> int:
    w = SCORING_WEIGHTS["activity"]
    attrs = {
        "category": activity["category"],
        "slot": activity["slot"],
        "tags": [],
    }
    ps = _price_score(activity["total_price"], budget_share)
    pref = _preference_score(attrs, prefs.get("likes", []), prefs.get("dislikes", []))
    rat = _rating_score(activity["rating"])
    conv = {"morning": 70, "afternoon": 65, "evening": 60, "full_day": 80}.get(activity["slot"], 60)
    return int(w["price"] * ps + w["preference"] * pref + w["rating"] * rat + w["convenience"] * conv)


def _flight_tags(flight: dict, all_flights: list, prefs: dict) -> list:
    tags = json.loads(flight.get("tags", "[]"))
    result = list(tags)
    prices = [f["total_price"] for f in all_flights]
    if flight["total_price"] == min(prices):
        result.append("cheapest")
    if flight.get("score") == max(f.get("score", 0) for f in all_flights):
        result.append("best_value")
    dep = flight["departure_time"]
    dislikes = prefs.get("dislikes", [])
    if any("early" in d.lower() for d in dislikes) and dep >= EARLY_FLIGHT_CUTOFF:
        result.append("no_early_flight")
    return list(dict.fromkeys(result))  # deduplicate preserving order


def _stay_tags(stay: dict, all_stays: list) -> list:
    tags = []
    prices = [s["total_price"] for s in all_stays]
    if stay["total_price"] == min(prices):
        tags.append("cheapest")
    if stay.get("score") == max(s.get("score", 0) for s in all_stays):
        tags.append("best_value")
    if stay["area"] == "beachfront":
        tags.append("beachfront")
    ratings = [s["rating"] for s in all_stays]
    if stay["rating"] == max(ratings):
        tags.append("best_rated")
    return tags


def _activity_tags(activity: dict, all_activities: list) -> list:
    tags = []
    prices = [a["total_price"] for a in all_activities]
    if activity["total_price"] == min(prices):
        tags.append("cheapest")
    if activity.get("score") == max(a.get("score", 0) for a in all_activities):
        tags.append("best_value")
    ratings = [a["rating"] for a in all_activities]
    if activity["rating"] == max(ratings):
        tags.append("best_rated")
    return tags


def _flight_reason(flight: dict, all_flights: list, prefs: dict, cheapest_price: int) -> str:
    dep = flight["departure_time"]
    total = flight["total_price"]
    diff = total - cheapest_price
    dislikes = prefs.get("dislikes", [])
    is_early = dep < EARLY_FLIGHT_CUTOFF
    hates_early = any("early" in d.lower() for d in dislikes)

    parts = []
    if is_early and hates_early:
        parts.append(f"Departs at {dep} — this conflicts with your preference against early flights.")
    elif not is_early and hates_early:
        parts.append(f"Departs at {dep}, avoiding early mornings as you prefer.")

    if diff == 0:
        parts.append(f"Cheapest option at {format_inr(total)} for your group.")
    elif diff > 0:
        parts.append(f"{format_inr(diff)} more than the cheapest option ({format_inr(total)} total).")
    else:
        parts.append(f"{format_inr(-diff)} cheaper than the priciest option ({format_inr(total)} total).")

    if not parts:
        parts.append(f"Departs {dep}, total {format_inr(total)} for your group.")

    return " ".join(parts)


def _stay_reason(stay: dict, all_stays: list, prefs: dict, cheapest_price: int) -> str:
    diff = stay["total_price"] - cheapest_price
    parts = []

    area_desc = {
        "beachfront": "beachfront location",
        "city_centre": "city-centre location",
        "near_airport": "near-airport location",
    }.get(stay["area"], stay["area"])

    likes = prefs.get("likes", [])
    if any(k in ("beach", "beaches", "beachfront") for k in likes) and stay["area"] == "beachfront":
        parts.append(f"{area_desc.capitalize()} matches your beach preference.")
    else:
        parts.append(f"{area_desc.capitalize()}.")

    parts.append(f"Rated {stay['rating']}/5.")

    if diff == 0:
        parts.append(f"Cheapest option at {format_inr(stay['total_price'])} total.")
    elif diff > 0:
        parts.append(f"{format_inr(diff)} more than the cheapest option.")

    return " ".join(parts)


def _activity_reason(activity: dict, all_activities: list, prefs: dict) -> str:
    parts = [f"{activity['slot'].replace('_', ' ').capitalize()} activity ({activity['duration_hours']}h)."]
    parts.append(f"Rated {activity['rating']}/5.")
    parts.append(f"{format_inr(activity['total_price'])} for your group.")
    return " ".join(parts)


# ── Public Search Functions ─────────────────────────────────────────

def search_flights(
    trip_id: str,
    origin: str,
    destination: str,
    date: str,
    sort_by: str = "score",
    max_results: int = 5,
    notes_out: Optional[list[str]] = None,
) -> list[dict]:
    """Search flights. Returns scored and sorted list."""
    trip = get_trip(trip_id)
    prefs = trip["preferences"]
    traveller_count = trip["traveller_count"]

    # Resolve cities (exact, alias, region, fuzzy)
    origin_code, o_kind, o_note = resolve_city_with_info(origin)
    if not origin_code:
        msg, hint = format_unsupported_destination_error(origin)
        raise SearchError(ErrorCode.UNSUPPORTED_ROUTE, msg, next_hint=hint)
    if o_kind == "fuzzy" and o_note and notes_out is not None:
        notes_out.append(o_note)

    dest_code, d_kind, d_note = resolve_city_with_info(destination)
    if not dest_code:
        msg, hint = format_unsupported_destination_error(destination)
        raise SearchError(ErrorCode.UNSUPPORTED_ROUTE, msg, next_hint=hint)
    if d_kind == "fuzzy" and d_note and notes_out is not None:
        notes_out.append(d_note)

    try:
        validate_date_in_seed_range(date)
    except ValueError as e:
        raise SearchError(ErrorCode.INVALID_DATE, str(e))

    rows = query(
        "SELECT * FROM flights WHERE origin=? AND destination=? AND date=? AND seats_left >= ? ORDER BY departure_time",
        (origin_code, dest_code, date, traveller_count),
    )
    if not rows:
        return []

    budget_share = int(trip["budget"] * BUDGET_SPLIT["flights"])
    flights = []
    for r in rows:
        f = dict(r)
        f["total_price"] = f["price_per_person"] * traveller_count
        f["tags_list"] = json.loads(f.get("tags", "[]"))
        f["score"] = _compute_flight_score(f, budget_share, prefs)
        flights.append(f)

    # Assign tags after scoring (need all scores)
    cheapest = min(f["total_price"] for f in flights)
    for f in flights:
        f["tags_list"] = _flight_tags(f, flights, prefs)
        f["reason"] = _flight_reason(f, flights, prefs, cheapest)
        f["group_fit"] = _group_fit(trip_id, {"departure_time": f["departure_time"], "tags": f["tags_list"]})

    if sort_by == "price":
        flights.sort(key=lambda f: f["total_price"])
    elif sort_by == "departure_time":
        flights.sort(key=lambda f: f["departure_time"])
    else:
        flights.sort(key=lambda f: -f["score"])

    return [_format_flight(f, traveller_count) for f in flights[:max_results]]


def _format_flight(f: dict, traveller_count: int) -> dict:
    from config import REFUND_RATE, FLIGHT_CHANGE_FEE_PER_TRAVELLER
    return {
        "id": f["id"],
        "airline": f["airline"],
        "origin": f["origin"],
        "destination": f["destination"],
        "date": f["date"],
        "departure_time": f["departure_time"],
        "arrival_time": f["arrival_time"],
        "price_per_person": f["price_per_person"],
        "total_price": f["total_price"],
        "seats_left": f["seats_left"],
        "score": f["score"],
        "tags": f["tags_list"],
        "reason": f["reason"],
        "group_fit": f.get("group_fit", ""),
        "cancellation_policy": f"Cancellation refunds {int(REFUND_RATE['flight']*100)}% of fare.",
        "change_policy": f"Change fee: {format_inr(FLIGHT_CHANGE_FEE_PER_TRAVELLER * traveller_count)} total (₹{FLIGHT_CHANGE_FEE_PER_TRAVELLER}/traveller) plus any fare difference.",
    }


def search_stays(
    trip_id: str,
    city: str,
    check_in: str,
    check_out: str,
    category: Optional[str] = None,
    sort_by: str = "score",
    max_results: int = 5,
    notes_out: Optional[list[str]] = None,
) -> list[dict]:
    """Search stays. Returns scored and sorted list."""
    trip = get_trip(trip_id)
    prefs = trip["preferences"]
    traveller_count = trip["traveller_count"]

    city_code, c_kind, c_note = resolve_city_with_info(city)
    if not city_code:
        msg, hint = format_unsupported_destination_error(city)
        raise SearchError(ErrorCode.UNSUPPORTED_ROUTE, msg, next_hint=hint)
    if c_kind == "fuzzy" and c_note and notes_out is not None:
        notes_out.append(c_note)

    try:
        validate_date_in_seed_range(check_in)
        validate_date_in_seed_range(check_out)
        nights = nights_between(check_in, check_out)
    except ValueError as e:
        raise SearchError(ErrorCode.INVALID_DATE, str(e))
    if nights <= 0:
        raise SearchError(ErrorCode.INVALID_DATE, "Check-out must be after check-in.")

    rooms = rooms_needed(traveller_count)
    sql = "SELECT * FROM stays WHERE city=? AND rooms_left >= ?"
    params: list = [city_code, rooms]
    if category:
        sql += " AND category=?"
        params.append(category)
    rows = query(sql, tuple(params))
    if not rows:
        return []

    budget_share = int(trip["budget"] * BUDGET_SPLIT["stays"])
    stays = []
    for r in rows:
        s = dict(r)
        s["nights"] = nights
        s["rooms"] = rooms
        s["total_price"] = s["price_per_night"] * nights * rooms
        s["amenities_list"] = json.loads(s.get("amenities", "[]"))
        s["score"] = _compute_stay_score(s, budget_share, prefs)
        stays.append(s)

    cheapest = min(s["total_price"] for s in stays)
    for s in stays:
        s["tags_list"] = _stay_tags(s, stays)
        s["reason"] = _stay_reason(s, stays, prefs, cheapest)
        s["group_fit"] = _group_fit(trip_id, {"area": s["area"], "category": s["category"], "amenities": s["amenities_list"], "tags": []})

    if sort_by == "price":
        stays.sort(key=lambda s: s["total_price"])
    elif sort_by == "rating":
        stays.sort(key=lambda s: -s["rating"])
    else:
        stays.sort(key=lambda s: -s["score"])

    return [_format_stay(s, nights, rooms) for s in stays[:max_results]]


def _format_stay(s: dict, nights: int, rooms: int) -> dict:
    from config import REFUND_RATE
    return {
        "id": s["id"],
        "name": s["name"],
        "city": s["city"],
        "area": s["area"],
        "category": s["category"],
        "price_per_night": s["price_per_night"],
        "nights": nights,
        "rooms": rooms,
        "total_price": s["total_price"],
        "rating": s["rating"],
        "amenities": s["amenities_list"],
        "rooms_left": s["rooms_left"],
        "score": s["score"],
        "tags": s["tags_list"],
        "reason": s["reason"],
        "group_fit": s.get("group_fit", ""),
        "cancellation_policy": f"Cancellation refunds {int(REFUND_RATE['stay']*100)}% of total.",
        "change_policy": "Date changes: no fee, only price difference. Availability rechecked.",
    }


def search_activities(
    trip_id: str,
    city: str,
    date: Optional[str] = None,
    category: Optional[str] = None,
    sort_by: str = "score",
    max_results: int = 8,
    notes_out: Optional[list[str]] = None,
) -> list[dict]:
    """Search activities. Returns scored and sorted list."""
    trip = get_trip(trip_id)
    prefs = trip["preferences"]
    traveller_count = trip["traveller_count"]

    city_code, c_kind, c_note = resolve_city_with_info(city)
    if not city_code:
        msg, hint = format_unsupported_destination_error(city)
        raise SearchError(ErrorCode.UNSUPPORTED_ROUTE, msg, next_hint=hint)
    if c_kind == "fuzzy" and c_note and notes_out is not None:
        notes_out.append(c_note)

    if date:
        try:
            validate_date_in_seed_range(date)
        except ValueError as e:
            raise SearchError(ErrorCode.INVALID_DATE, str(e))

    sql = "SELECT * FROM activities WHERE city=? AND spots_left >= ?"
    params: list = [city_code, traveller_count]
    if category:
        sql += " AND category=?"
        params.append(category)
    rows = query(sql, tuple(params))
    if not rows:
        return []

    budget_share = int(trip["budget"] * BUDGET_SPLIT["activities"])
    activities = []
    for r in rows:
        a = dict(r)
        a["total_price"] = a["price_per_person"] * traveller_count
        a["score"] = _compute_activity_score(a, budget_share, prefs)
        activities.append(a)

    for a in activities:
        a["tags_list"] = _activity_tags(a, activities)
        a["reason"] = _activity_reason(a, activities, prefs)
        a["group_fit"] = _group_fit(trip_id, {"category": a["category"], "slot": a["slot"], "tags": []})

    if sort_by == "price":
        activities.sort(key=lambda a: a["total_price"])
    else:
        activities.sort(key=lambda a: -a["score"])

    return [_format_activity(a, traveller_count) for a in activities[:max_results]]


def _format_activity(a: dict, traveller_count: int) -> dict:
    from config import REFUND_RATE
    return {
        "id": a["id"],
        "name": a["name"],
        "city": a["city"],
        "category": a["category"],
        "price_per_person": a["price_per_person"],
        "total_price": a["total_price"],
        "duration_hours": a["duration_hours"],
        "slot": a["slot"],
        "spots_left": a["spots_left"],
        "rating": a["rating"],
        "score": a["score"],
        "tags": a["tags_list"],
        "reason": a["reason"],
        "group_fit": a.get("group_fit", ""),
        "cancellation_policy": f"Cancellation refunds {int(REFUND_RATE['activity']*100)}% — full refund.",
        "change_policy": "Date/slot changes: no fee.",
    }


def compare_options(trip_id: str, item_ids: list[str]) -> dict:
    """Compare 2–4 items side by side. All must be the same type."""
    if len(item_ids) < 2 or len(item_ids) > 4:
        raise SearchError(ErrorCode.VALIDATION_ERROR, "Provide 2 to 4 item IDs to compare.")

    trip = get_trip(trip_id)
    traveller_count = trip["traveller_count"]
    prefs = trip["preferences"]

    # Detect types from prefixes
    types = set()
    items = []
    for iid in item_ids:
        if iid.startswith("FL-"):
            row = query_one("SELECT * FROM flights WHERE id=?", (iid,))
            if not row:
                raise SearchError(ErrorCode.NOT_FOUND, f"Flight '{iid}' not found.")
            d = dict(row)
            d["total_price"] = d["price_per_person"] * traveller_count
            d["item_type"] = "flight"
            items.append(d)
            types.add("flight")
        elif iid.startswith("ST-"):
            row = query_one("SELECT * FROM stays WHERE id=?", (iid,))
            if not row:
                raise SearchError(ErrorCode.NOT_FOUND, f"Stay '{iid}' not found.")
            d = dict(row)
            d["item_type"] = "stay"
            items.append(d)
            types.add("stay")
        elif iid.startswith("AC-"):
            row = query_one("SELECT * FROM activities WHERE id=?", (iid,))
            if not row:
                raise SearchError(ErrorCode.NOT_FOUND, f"Activity '{iid}' not found.")
            d = dict(row)
            d["total_price"] = d["price_per_person"] * traveller_count
            d["item_type"] = "activity"
            items.append(d)
            types.add("activity")
        else:
            raise SearchError(ErrorCode.NOT_FOUND, f"Unknown item ID format: '{iid}'.")

    if len(types) > 1:
        raise SearchError(ErrorCode.VALIDATION_ERROR,
                          "All items to compare must be the same type (all flights, all stays, or all activities).")

    item_type = types.pop()
    prices = [i["total_price"] for i in items]
    min_price = min(prices)
    max_price = max(prices)

    # Find winners
    cheapest_id = items[prices.index(min_price)]["id"]
    best_value_id = max(items, key=lambda i: i.get("score", 0))["id"] if all("score" in i for i in items) else cheapest_id

    if item_type == "flight":
        # Score on-the-fly
        budget_share = int(trip["budget"] * BUDGET_SPLIT["flights"])
        for i in items:
            i["score"] = _compute_flight_score(i, budget_share, prefs)
        best_value_id = max(items, key=lambda i: i["score"])["id"]
        best_time_id = min(items, key=lambda i: i["departure_time"] if int(i["departure_time"][:2]) >= 8 else "99:99")["id"]
        winner_by = {
            "cheapest": cheapest_id,
            "best_value": best_value_id,
            "best_time": best_time_id,
        }
    elif item_type == "stay":
        budget_share = int(trip["budget"] * BUDGET_SPLIT["stays"])
        for i in items:
            nights = 1  # Approximate for comparison
            i["total_price"] = i["price_per_night"]  # per-night for fair compare if no context
            i["score"] = _compute_stay_score(i, budget_share, prefs)
        best_value_id = max(items, key=lambda i: i["score"])["id"]
        best_rated_id = max(items, key=lambda i: i["rating"])["id"]
        winner_by = {"cheapest": cheapest_id, "best_value": best_value_id, "best_rated": best_rated_id}
    else:
        budget_share = int(trip["budget"] * BUDGET_SPLIT["activities"])
        for i in items:
            i["score"] = _compute_activity_score(i, budget_share, prefs)
        best_value_id = max(items, key=lambda i: i["score"])["id"]
        best_rated_id = max(items, key=lambda i: i["rating"])["id"]
        winner_by = {"cheapest": cheapest_id, "best_value": best_value_id, "best_rated": best_rated_id}

    recommendation = best_value_id
    rec_item = next(i for i in items if i["id"] == recommendation)
    cheaper = [i for i in items if i["id"] != recommendation]
    price_diff = rec_item["total_price"] - min_price

    if item_type == "flight":
        reason = (
            f"'{rec_item['id']}' scores highest overall. "
            f"Departs {rec_item.get('departure_time', '')}. "
            f"{format_inr(price_diff)} more than the cheapest option but better suited to your preferences."
            if price_diff > 0
            else f"'{rec_item['id']}' is both the cheapest and highest-scoring option."
        )
    else:
        reason = (
            f"'{rec_item['id']}' scores highest overall considering your preferences, "
            f"price, and quality."
        )

    return {
        "item_type": item_type,
        "items": item_ids,
        "price_range": {
            "min": min_price,
            "max": max_price,
            "difference": max_price - min_price,
        },
        "winner_by_criterion": winner_by,
        "recommendation": recommendation,
        "recommendation_reason": reason,
    }
