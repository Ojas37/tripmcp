"""Regression tests for Phase 2 audit fixes."""

from datetime import timedelta

from config import seed_start_date
import server


def _t(tool_fn, **kwargs):
    return tool_fn(**kwargs)


def test_unsupported_preference_warning():
    s0 = seed_start_date()
    d1 = (s0 + timedelta(days=5)).isoformat()
    d2 = (s0 + timedelta(days=7)).isoformat()

    res = _t(
        server.create_trip,
        origin="Mumbai",
        destination="Goa",
        start_date=d1,
        end_date=d2,
        budget=50000,
        likes=["vegetarian", "quiet", "beaches"],
        dislikes=["direct_only"],
    )
    assert res["ok"]
    tid = res["data"]["trip_id"]

    fl = _t(server.search_flights, trip_id=tid, origin="Mumbai", destination="Goa", date=d1)
    assert fl["ok"]
    joined = " ".join(fl["warnings"]).lower()
    assert "vegetarian" in joined
    assert "quiet" in joined
    assert "direct_only" in joined


def test_not_found_trip_next_hint():
    fl = _t(
        server.search_flights,
        trip_id="TR-9999",
        origin="Mumbai",
        destination="Goa",
        date=seed_start_date().isoformat(),
    )
    assert not fl["ok"]
    assert fl["error_code"] == "NOT_FOUND"
    assert "create_trip" in fl["next_hint"]

    bud = _t(server.get_budget_status, trip_id="TR-9999")
    assert not bud["ok"]
    assert bud["error_code"] == "NOT_FOUND"
    assert "create_trip" in bud["next_hint"]


def test_same_day_trip_allowed():
    d1 = (seed_start_date() + timedelta(days=5)).isoformat()
    res = _t(
        server.create_trip,
        origin="Mumbai",
        destination="Goa",
        start_date=d1,
        end_date=d1,
        budget=30000,
        traveller_count=1,
    )
    assert res["ok"], f"Same-day trip should be allowed: {res}"
    tid = res["data"]["trip_id"]

    fl = _t(server.search_flights, trip_id=tid, origin="Mumbai", destination="Goa", date=d1)
    assert fl["ok"] and fl["data"]["count"] > 0
    bk = _t(server.book_item, trip_id=tid, item_id=fl["data"]["flights"][0]["id"])
    assert bk["ok"] and bk["budget"]["balanced"]

    # Stays still require check_out > check_in (at least 1 night)
    st = _t(server.search_stays, trip_id=tid, city="Goa", check_in=d1, check_out=d1)
    assert not st["ok"] and st["error_code"] == "INVALID_DATE"


def test_off_route_search_flights_warns():
    s0 = seed_start_date()
    d1 = (s0 + timedelta(days=5)).isoformat()
    d2 = (s0 + timedelta(days=7)).isoformat()
    res = _t(
        server.create_trip,
        origin="Mumbai",
        destination="Goa",
        start_date=d1,
        end_date=d2,
        budget=50000,
    )
    tid = res["data"]["trip_id"]

    fl = _t(server.search_flights, trip_id=tid, origin="Goa", destination="Kochi", date=d2)
    assert fl["ok"] and fl["data"]["count"] > 0
    assert any("does not match" in w.lower() for w in fl["warnings"])


def test_describe_capabilities_documents_limits():
    dc = _t(server.describe_capabilities)
    assert dc["ok"]
    limits = dc["data"].get("limitations", {})
    assert "route_scope" in limits
    assert "cost_split" in limits
    assert "confirmations" in limits
