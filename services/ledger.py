"""
Ledger service — append-only financial ledger, budget guard, and reconciliation.
This is the financial backbone of TripPilot. Build and test this before anything else.
"""

import json
import logging
from datetime import datetime
from typing import Optional

from config import ErrorCode
from db import atomic, query, query_one
from helpers import format_inr
from models import BudgetInfo

logger = logging.getLogger("trippilot.ledger")


# ── Ledger Entry Types ───────────────────────────────────────────────
KIND_CHARGE = "charge"
KIND_REFUND = "refund"
KIND_FEE = "fee"


def append_entry(
    trip_id: str,
    booking_id: str,
    kind: str,
    amount: int,
    note: str,
    cursor=None,
) -> int:
    """Append a ledger entry. Must be called inside an atomic() transaction.

    Args:
        trip_id: The trip this entry belongs to.
        booking_id: The booking this entry relates to.
        kind: 'charge', 'refund', or 'fee'.
        amount: Always positive integer rupees.
        note: Human-readable explanation.
        cursor: DB cursor from atomic() context manager.

    Returns:
        The new ledger entry's ID.
    """
    assert amount > 0, f"Ledger amount must be positive, got {amount}"
    assert kind in (KIND_CHARGE, KIND_REFUND, KIND_FEE), f"Invalid ledger kind: {kind}"

    now = datetime.utcnow().isoformat()
    if cursor is not None:
        cursor.execute(
            "INSERT INTO ledger_entries (trip_id, booking_id, kind, amount, note, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (trip_id, booking_id, kind, amount, note, now),
        )
        return cursor.lastrowid
    else:
        raise ValueError("append_entry must be called with a cursor from an atomic() transaction")


def get_budget(trip_id: str) -> Optional[BudgetInfo]:
    """Calculate and return the current budget status for a trip.
    Returns None if the trip doesn't exist.
    """
    trip = query_one("SELECT budget FROM trips WHERE id = ?", (trip_id,))
    if trip is None:
        return None

    total_budget = trip["budget"]
    rows = query(
        "SELECT kind, SUM(amount) as total FROM ledger_entries WHERE trip_id = ? GROUP BY kind",
        (trip_id,),
    )

    charges = 0
    refunds = 0
    fees = 0
    for row in rows:
        if row["kind"] == KIND_CHARGE:
            charges = row["total"]
        elif row["kind"] == KIND_REFUND:
            refunds = row["total"]
        elif row["kind"] == KIND_FEE:
            fees = row["total"]

    spent = charges + fees - refunds
    remaining = total_budget - spent
    over_budget = spent > total_budget

    # Independent cross-check
    balanced, cross_total = _reconcile(trip_id, spent)

    reconciliation = f"{format_inr(total_budget)} = {format_inr(spent)} spent + {format_inr(remaining)} remaining"

    return BudgetInfo(
        total=total_budget,
        spent=spent,
        remaining=remaining,
        over_budget=over_budget,
        reconciliation=reconciliation,
        balanced=balanced,
    )


def _reconcile(trip_id: str, spent: int) -> tuple[bool, int]:
    """Independent cross-check reconciliation.

    Verifies:
        spent == sum(active booking prices)
                + sum(unrefunded portion of cancelled/replaced bookings)
                + sum(change fees)

    Returns (balanced: bool, cross_total: int)
    """
    # Active bookings
    active_rows = query(
        "SELECT SUM(price) as total FROM bookings WHERE trip_id = ? AND status = 'active'",
        (trip_id,),
    )
    active_total = active_rows[0]["total"] or 0

    # Cancelled/replaced bookings: sum of (charge - refund) per booking
    # i.e., the fee kept on each non-active booking
    cancelled_rows = query(
        """
        SELECT b.id, b.price as booked_price,
               COALESCE(SUM(CASE WHEN le.kind='refund' THEN le.amount ELSE 0 END), 0) as refunded
        FROM bookings b
        LEFT JOIN ledger_entries le ON le.booking_id = b.id AND le.trip_id = ?
        WHERE b.trip_id = ? AND b.status IN ('cancelled', 'replaced')
        GROUP BY b.id
        """,
        (trip_id, trip_id),
    )
    cancelled_kept = sum((r["booked_price"] - r["refunded"]) for r in cancelled_rows)

    # Change fees (fee-kind entries)
    fee_rows = query(
        "SELECT COALESCE(SUM(amount), 0) as total FROM ledger_entries WHERE trip_id = ? AND kind = 'fee'",
        (trip_id,),
    )
    fee_total = fee_rows[0]["total"] or 0

    cross_total = active_total + cancelled_kept + fee_total
    balanced = cross_total == spent

    if not balanced:
        logger.error(
            f"RECONCILIATION FAILURE trip={trip_id}: "
            f"spent={spent}, cross_total={cross_total} "
            f"(active={active_total}, cancelled_kept={cancelled_kept}, fees={fee_total})"
        )

    return balanced, cross_total


def budget_guard(trip_id: str, amount: int, allow_over: bool = False) -> tuple[bool, int]:
    """Check if adding `amount` to spent would exceed the budget.

    Returns (ok: bool, shortfall: int).
    shortfall is 0 when ok is True, positive when it would exceed budget.
    """
    budget = get_budget(trip_id)
    if budget is None:
        return False, 0

    if allow_over:
        return True, 0

    if budget.spent + amount > budget.total:
        shortfall = (budget.spent + amount) - budget.total
        return False, shortfall

    return True, 0
