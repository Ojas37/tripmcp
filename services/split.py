"""
Split service (P1) — group cost splitting and balance calculation.
Only activate after P0 is stable.
"""

import logging
import math
from db import query, query_one
from helpers import format_inr
from services.trip import get_trip

logger = logging.getLogger("trippilot.split")


def split_costs(trip_id: str, method: str = "equal") -> dict:
    """Calculate how costs split among travellers.

    For P1 this uses the booking's traveller_count and splits evenly.
    With the full travellers table populated, this can be per-person.

    Returns per-person totals, net balances, and minimum settlement transfers.
    """
    get_trip(trip_id)

    travellers = query("SELECT * FROM travellers WHERE trip_id=?", (trip_id,))
    if not travellers:
        return {
            "message": "No travellers registered. Use add_traveller to add named travellers first.",
            "split": [],
            "transfers": [],
        }

    traveller_list = [dict(t) for t in travellers]
    n = len(traveller_list)

    # Total spent from ledger (includes active bookings, cancellation fees kept, and change fees)
    from services.ledger import get_budget
    bud = get_budget(trip_id)
    total = bud.spent if bud else 0
    share = total // n
    remainder = total % n

    split_result = []
    for i, t in enumerate(traveller_list):
        # Remainder rupee goes to first person (payer)
        person_share = share + (remainder if i == 0 else 0)
        split_result.append({
            "traveller_id": t["id"],
            "name": t["name"],
            "share": person_share,
            "share_formatted": format_inr(person_share),
        })

    # Minimum settlement: greedy algorithm
    # For MVP: assume first traveller paid for everything
    payer = split_result[0]
    transfers = []
    for person in split_result[1:]:
        if person["share"] > 0:
            transfers.append({
                "from": person["name"],
                "to": payer["name"],
                "amount": person["share"],
                "amount_formatted": format_inr(person["share"]),
                "description": f"{person['name']} pays {payer['name']} {format_inr(person['share'])}",
            })

    return {
        "total_spent": total,
        "total_formatted": format_inr(total),
        "traveller_count": n,
        "split_method": method,
        "split": split_result,
        "transfers": transfers,
        "summary": f"Total {format_inr(total)} split {n} ways. Each owes approximately {format_inr(share)}.",
    }


def add_traveller(trip_id: str, name: str, likes: list = None, dislikes: list = None) -> dict:
    """Add a named traveller to a trip."""
    import json
    from datetime import datetime
    from db import atomic
    from helpers import format_inr

    get_trip(trip_id)

    if not name or len(name) > 200:
        from services.trip import TripError
        from config import ErrorCode
        raise TripError(ErrorCode.VALIDATION_ERROR, "Traveller name must be between 1 and 200 characters.")

    prefs = json.dumps({"likes": likes or [], "dislikes": dislikes or []})

    with atomic() as cur:
        existing = cur.execute("SELECT COUNT(*) as cnt FROM travellers WHERE trip_id=?", (trip_id,)).fetchone()
        seq = existing["cnt"] + 1
        traveller_id = f"{trip_id}-TV-{seq:03d}"
        cur.execute(
            "INSERT INTO travellers (id, trip_id, name, preferences) VALUES (?,?,?,?)",
            (traveller_id, trip_id, name, prefs),
        )

    return {
        "traveller_id": traveller_id,
        "name": name,
        "trip_id": trip_id,
        "preferences": {"likes": likes or [], "dislikes": dislikes or []},
    }


def set_traveller_preferences(
    trip_id: str,
    traveller_id: str,
    likes: list = None,
    dislikes: list = None,
) -> dict:
    """Store per-person likes and dislikes for a registered traveller."""
    import json
    from db import atomic
    from config import ErrorCode
    from services.trip import TripError

    get_trip(trip_id)
    row = query_one("SELECT * FROM travellers WHERE id=? AND trip_id=?", (traveller_id, trip_id))
    if not row:
        raise TripError(ErrorCode.NOT_FOUND, f"Traveller '{traveller_id}' not found in trip '{trip_id}'.")

    current = json.loads(row["preferences"] or "{}")
    if likes is not None:
        current["likes"] = likes
    if dislikes is not None:
        current["dislikes"] = dislikes

    with atomic() as cur:
        cur.execute(
            "UPDATE travellers SET preferences=? WHERE id=? AND trip_id=?",
            (json.dumps(current), traveller_id, trip_id),
        )

    return {
        "traveller_id": traveller_id,
        "name": row["name"],
        "trip_id": trip_id,
        "preferences": current,
    }
