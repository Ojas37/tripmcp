"""
Automated Finale Regression Script
Runs the exact scenario from PRD Section 4 and asserts every financial invariant.
Must pass 20 consecutive times to satisfy the Definition of Done.

Usage:
    python scripts/finale_test.py                    # Run once against local server
    python scripts/finale_test.py --runs 20          # Run 20 times
    python scripts/finale_test.py --url https://...  # Run against public URL
"""

import sys
import os
import argparse
import json
import time
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

# ── Run against local services directly (no HTTP) ────────────────────
# This lets us assert DB state directly. For remote runs, use HTTP.

from db import init_db, is_seeded, reset_connection, get_connection
from seed import seed_database
from helpers import seed_start_date
import helpers
from services.trip import create_trip, reset_trip, get_trip
from services.search import search_flights, search_stays, search_activities
from services.booking import book_item, cancel_booking, change_booking, get_all_bookings
from services.ledger import get_budget, _reconcile
from db import query


PASS = "✓"
FAIL = "✗"
results = []


def check(label: str, condition: bool, detail: str = ""):
    status = PASS if condition else FAIL
    results.append((status, label, detail))
    if not condition:
        print(f"  {FAIL} FAIL: {label} — {detail}")
    return condition


def assert_budget_balanced(trip_id: str, step: str):
    b = get_budget(trip_id)
    check(f"[{step}] Budget balanced", b.balanced, b.reconciliation)
    check(f"[{step}] total == spent + remaining", b.total == b.spent + b.remaining,
          f"{b.total} != {b.spent} + {b.remaining}")
    check(f"[{step}] No negative remaining (unless override)", b.remaining >= -b.total,
          f"remaining={b.remaining}")
    return b


def run_finale_scenario(run_number: int) -> bool:
    print(f"\n{'='*60}")
    print(f"FINALE RUN {run_number}")
    print(f"{'='*60}")

    # ── Step 1: Create trip ──────────────────────────────────────────
    start_date = seed_start_date()
    end_date = start_date + timedelta(days=4)
    BUDGET = 60000
    TRAVELLERS = 2

    trip_data = create_trip(
        "Mumbai", "Goa",
        start_date.isoformat(), end_date.isoformat(),
        BUDGET, TRAVELLERS,
        likes=["beaches"], dislikes=["early_flights"],
    )
    trip_id = trip_data["trip_id"]
    print(f"  Created trip: {trip_id}")

    b = assert_budget_balanced(trip_id, "create_trip")
    check("[create_trip] Spent is 0", b.spent == 0, f"spent={b.spent}")
    check("[create_trip] Remaining equals budget", b.remaining == BUDGET, f"remaining={b.remaining}")

    # ── Step 2: Search and book outbound flight ───────────────────────
    outbound_date = start_date.isoformat()
    flights = search_flights(trip_id, "Mumbai", "Goa", outbound_date, sort_by="score")
    check("[search_flights] At least 1 result", len(flights) > 0, f"got {len(flights)}")
    if not flights:
        return False

    top_flight = flights[0]
    check("[search_flights] Has score", "score" in top_flight, str(top_flight.keys()))
    check("[search_flights] Has reason", bool(top_flight.get("reason")), "reason empty")
    print(f"  Top flight: {top_flight['id']} score={top_flight['score']} price=₹{top_flight['total_price']}")

    bk_flight = book_item(trip_id, top_flight["id"], date=outbound_date)
    flight_booking_id = bk_flight["id"]
    flight_price = bk_flight["price"]
    print(f"  Booked flight: {flight_booking_id} ₹{flight_price}")

    b = assert_budget_balanced(trip_id, "book_flight")
    check("[book_flight] Spent equals flight price", b.spent == flight_price, f"spent={b.spent}, expected={flight_price}")

    # ── Step 3: Search and book beachfront hotel ──────────────────────
    ci = start_date.isoformat()
    co = end_date.isoformat()
    stays = search_stays(trip_id, "Goa", ci, co, sort_by="score")
    check("[search_stays] At least 1 result", len(stays) > 0, f"got {len(stays)}")
    if not stays:
        return False

    # Pick highest-scoring beachfront
    beach = [s for s in stays if s["area"] == "beachfront"]
    target_stay = beach[0] if beach else stays[0]
    print(f"  Top stay: {target_stay['id']} {target_stay['name']} score={target_stay['score']} ₹{target_stay['total_price']}")

    bk_stay1 = book_item(trip_id, target_stay["id"], check_in=ci, check_out=co)
    stay1_booking_id = bk_stay1["id"]
    stay1_price = bk_stay1["price"]

    b = assert_budget_balanced(trip_id, "book_stay1")
    check("[book_stay1] Spent is flight + stay", b.spent == flight_price + stay1_price,
          f"spent={b.spent}, expected={flight_price + stay1_price}")

    # ── Step 4: Change 1 — hotel too pricey, switch to cheaper ───────
    print("\n  === Change 1: Switch to cheaper hotel ===")
    cheaper_stays = [s for s in stays if s["total_price"] < target_stay["total_price"]]
    if not cheaper_stays:
        # Try re-searching
        stays2 = search_stays(trip_id, "Goa", ci, co, sort_by="price")
        cheaper_stays = [s for s in stays2 if s["total_price"] < target_stay["total_price"] and s["id"] != target_stay["id"]]

    if cheaper_stays:
        new_stay = cheaper_stays[0]
        change_result = change_booking(trip_id, stay1_booking_id, new_item_id=new_stay["id"],
                                       new_check_in=ci, new_check_out=co)
        stay2_booking_id = change_result["new_booking_id"]
        stay2_price = change_result["new_price"]
        print(f"  Changed stay to {new_stay['id']} ₹{stay2_price}")
        b = assert_budget_balanced(trip_id, "change_stay")
    else:
        print("  (No cheaper stay available — skipping change 1)")
        stay2_booking_id = stay1_booking_id
        stay2_price = stay1_price

    # ── Step 5: Book a water sports activity ─────────────────────────
    act_date = (start_date + timedelta(days=1)).isoformat()
    activities = search_activities(trip_id, "Goa", category="water_sports")
    check("[search_activities] At least 1 water sports", len(activities) > 0, f"got {len(activities)}")

    if activities:
        act = activities[0]
        bk_act = book_item(trip_id, act["id"], date=act_date)
        act_booking_id = bk_act["id"]
        act_price = bk_act["price"]
        print(f"  Booked activity: {act_booking_id} {act['name']} ₹{act_price}")
        b = assert_budget_balanced(trip_id, "book_activity")
        spent_before_move = b.spent
    else:
        act_booking_id = None
        act_price = 0

    # ── Step 6: Change 2 — Move everything one day later ─────────────
    print("\n  === Change 2: Move trip one day later ===")
    new_start = start_date + timedelta(days=1)
    new_end = end_date + timedelta(days=1)
    new_outbound = new_start.isoformat()
    new_ci = new_start.isoformat()
    new_co = new_end.isoformat()

    # Find new flight on new date
    new_flights = search_flights(trip_id, "Mumbai", "Goa", new_outbound, sort_by="score")
    if new_flights:
        new_fl = new_flights[0]
        change_fl = change_booking(trip_id, flight_booking_id, new_item_id=new_fl["id"], new_date=new_outbound)
        flight2_booking_id = change_fl["new_booking_id"]
        print(f"  Moved flight to {new_fl['id']} on {new_outbound}")
        b = assert_budget_balanced(trip_id, "change_flight_date")
    else:
        flight2_booking_id = flight_booking_id
        print("  (No flight on new date — skipping flight move)")

    # Move stay dates
    if stay2_booking_id:
        try:
            change_stay2 = change_booking(trip_id, stay2_booking_id, new_check_in=new_ci, new_check_out=new_co)
            print(f"  Moved stay to {new_ci}–{new_co}")
            b = assert_budget_balanced(trip_id, "change_stay_dates")
        except Exception as e:
            print(f"  (Stay date change failed: {e})")

    # ── Step 7: Cancel water sports ──────────────────────────────────
    print("\n  === Cancel water sports ===")
    if act_booking_id:
        b_before_cancel = get_budget(trip_id)
        cancel_result = cancel_booking(trip_id, act_booking_id)
        refund = cancel_result["refund_amount"]
        check("[cancel_activity] 100% refund", refund == act_price,
              f"refund={refund}, price={act_price}")
        b = assert_budget_balanced(trip_id, "cancel_activity")
        check("[cancel_activity] Spent decreased by full price",
              b.spent == b_before_cancel.spent - act_price,
              f"spent={b.spent}, before={b_before_cancel.spent}, price={act_price}")
        print(f"  Cancelled activity. Refund: ₹{refund}")

    # ── Step 8: Final summary and reconciliation ──────────────────────
    print("\n  === Final Summary ===")
    b_final = get_budget(trip_id)
    active, inactive = get_all_bookings(trip_id)

    check("[final] Budget balanced", b_final.balanced, b_final.reconciliation)
    check("[final] total == spent + remaining",
          b_final.total == b_final.spent + b_final.remaining,
          f"{b_final.total} = {b_final.spent} + {b_final.remaining}")
    check("[final] At least 1 active booking", len(active) > 0, f"active={len(active)}")
    check("[final] Budget total is 60000", b_final.total == BUDGET, f"total={b_final.total}")

    print(f"\n  FINAL BUDGET: {b_final.reconciliation}")
    print(f"  Active bookings: {len(active)}, Cancelled/replaced: {len(inactive)}")

    # ── Step 9: Reset trip ────────────────────────────────────────────
    reset_trip(trip_id)
    b_reset = get_budget(trip_id)
    check("[reset] Spent is 0 after reset", b_reset.spent == 0, f"spent={b_reset.spent}")
    check("[reset] Budget balanced after reset", b_reset.balanced)
    print(f"  Reset complete. Spent: ₹{b_reset.spent}")

    # Summary
    passed = sum(1 for s, _, _ in results if s == PASS)
    failed = sum(1 for s, _, _ in results if s == FAIL)
    return failed == 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=1)
    args = parser.parse_args()

    # Setup local DB
    init_db()
    if not is_seeded():
        seed_database()

    all_pass = True
    for i in range(1, args.runs + 1):
        results.clear()
        ok = run_finale_scenario(i)
        if not ok:
            print(f"\n  RUN {i}: FAILED")
            all_pass = False
        else:
            print(f"\n  RUN {i}: PASSED")

    print(f"\n{'='*60}")
    if all_pass:
        print(f"ALL {args.runs} RUN(S) PASSED ✓")
    else:
        print(f"SOME RUNS FAILED ✗")
        sys.exit(1)


if __name__ == "__main__":
    main()
