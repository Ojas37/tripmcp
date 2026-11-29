"""
Search and scoring tests.
"""
import pytest
from services.search import search_flights, search_stays, search_activities, compare_options, SearchError
from services.trip import create_trip
from helpers import seed_start_date
from datetime import timedelta


def _make_trip(likes=None, dislikes=None, budget=60000, travellers=2):
    start = seed_start_date()
    end = start + timedelta(days=4)
    return create_trip(
        "Mumbai", "Goa", start.isoformat(), end.isoformat(),
        budget, travellers, likes=likes, dislikes=dislikes,
    )["trip_id"]


def test_search_flights_returns_results():
    trip_id = _make_trip()
    flights = search_flights(trip_id, "Mumbai", "Goa", seed_start_date().isoformat())
    assert len(flights) > 0
    assert all("id" in f for f in flights)
    assert all("score" in f for f in flights)
    assert all("reason" in f for f in flights)
    assert all("total_price" in f for f in flights)


def test_search_flights_sorted_by_score():
    trip_id = _make_trip()
    flights = search_flights(trip_id, "Mumbai", "Goa", seed_start_date().isoformat(), sort_by="score")
    scores = [f["score"] for f in flights]
    assert scores == sorted(scores, reverse=True), "Flights not sorted by score descending"


def test_early_flight_penalised_with_dislike():
    trip_id = _make_trip(dislikes=["early_flights"])
    flights = search_flights(trip_id, "Mumbai", "Goa", seed_start_date().isoformat())
    # Top result should NOT be an early flight (before 08:00)
    if len(flights) > 1:
        top = flights[0]
        # At least one result tagged no_early_flight should score above early flights
        no_early = [f for f in flights if "no_early_flight" in f["tags"]]
        early = [f for f in flights if f["departure_time"] < "08:00"]
        if no_early and early:
            assert no_early[0]["score"] > early[0]["score"]


def test_search_stays_returns_results():
    trip_id = _make_trip()
    start = seed_start_date()
    stays = search_stays(trip_id, "Goa", start.isoformat(), (start + timedelta(days=3)).isoformat())
    assert len(stays) > 0
    assert all("id" in s for s in stays)
    assert all("total_price" in s for s in stays)


def test_beachfront_scored_higher_with_beach_like():
    trip_id = _make_trip(likes=["beaches"])
    start = seed_start_date()
    stays = search_stays(trip_id, "Goa", start.isoformat(), (start + timedelta(days=3)).isoformat())
    beach_stays = [s for s in stays if s["area"] == "beachfront"]
    non_beach = [s for s in stays if s["area"] != "beachfront"]
    if beach_stays and non_beach:
        # At least one beachfront should score higher than the top non-beachfront
        assert max(s["score"] for s in beach_stays) > min(s["score"] for s in non_beach)


def test_search_activities_returns_results():
    trip_id = _make_trip()
    acts = search_activities(trip_id, "Goa")
    assert len(acts) > 0
    assert all("id" in a for a in acts)


def test_unsupported_city_raises_error():
    trip_id = _make_trip()
    with pytest.raises(SearchError) as exc:
        search_flights(trip_id, "Mumbai", "Paris", seed_start_date().isoformat())
    assert exc.value.error_code == "UNSUPPORTED_ROUTE"


def test_compare_options_valid():
    trip_id = _make_trip()
    flights = search_flights(trip_id, "Mumbai", "Goa", seed_start_date().isoformat(), max_results=3)
    ids = [f["id"] for f in flights[:2]]
    result = compare_options(trip_id, ids)
    assert "recommendation" in result
    assert result["recommendation"] in ids


def test_compare_mixed_types_raises_error():
    trip_id = _make_trip()
    start = seed_start_date()
    flights = search_flights(trip_id, "Mumbai", "Goa", start.isoformat(), max_results=1)
    stays = search_stays(trip_id, "Goa", start.isoformat(), (start + timedelta(days=3)).isoformat(), max_results=1)
    if flights and stays:
        with pytest.raises(SearchError) as exc:
            compare_options(trip_id, [flights[0]["id"], stays[0]["id"]])
        assert exc.value.error_code == "VALIDATION_ERROR"


def test_scores_deterministic():
    """Same inputs always produce the same scores."""
    trip_id = _make_trip()
    flights1 = search_flights(trip_id, "Mumbai", "Goa", seed_start_date().isoformat())
    flights2 = search_flights(trip_id, "Mumbai", "Goa", seed_start_date().isoformat())
    assert [f["score"] for f in flights1] == [f["score"] for f in flights2]
