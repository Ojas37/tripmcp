"""Regression tests for optional send_confirmation_email tool (mocked HTTP only)."""
import json
import threading
import time
from datetime import timedelta
from unittest.mock import MagicMock

import httpx
import pytest

from db import atomic, query, query_one
from helpers import seed_start_date
from services.booking import book_item, cancel_booking
from services.ledger import get_budget
from services.trip import create_trip
import server


def _setup_trip_with_booking():
    start = seed_start_date()
    end = start + timedelta(days=3)
    tid = create_trip("Mumbai", "Goa", start.isoformat(), end.isoformat(), 60000, 2)["trip_id"]
    fl = query_one("SELECT id, date FROM flights WHERE origin='BOM' AND destination='GOI' AND date=? LIMIT 1", (start.isoformat(),))
    st = query_one("SELECT id FROM stays WHERE city='GOI' LIMIT 1")
    bk_fl = book_item(tid, fl["id"], date=fl["date"])
    bk_st = book_item(tid, st["id"], check_in=start.isoformat(), check_out=end.isoformat())
    return tid, bk_fl["id"], bk_st["id"]


def test_disabled_by_default_returns_text_no_network(monkeypatch):
    monkeypatch.delenv("EMAIL_ENABLED", raising=False)
    monkeypatch.delenv("EMAIL_API_KEY", raising=False)
    monkeypatch.delenv("EMAIL_FROM", raising=False)

    mock_post = MagicMock(side_effect=AssertionError("Must not call network when disabled"))
    monkeypatch.setattr(httpx, "post", mock_post)

    tid, bk_id, _ = _setup_trip_with_booking()
    bud_before = get_budget(tid)
    res = server.send_confirmation_email(tid, "john@gmail.com", bk_id)

    assert res["ok"] is True
    assert res["data"]["email_status"] == "disabled"
    assert "not enabled" in res["message"].lower()
    assert "TRIPPILOT BOOKING CONFIRMATION" in res["data"]["confirmation_text"]
    assert res["budget"]["balanced"] is True
    assert get_budget(tid).spent == bud_before.spent
    assert mock_post.call_count == 0


def test_missing_api_key_or_sender_returns_disabled(monkeypatch):
    mock_post = MagicMock(side_effect=AssertionError("Must not call network when key/sender missing"))
    monkeypatch.setattr(httpx, "post", mock_post)

    tid, bk_id, _ = _setup_trip_with_booking()
    monkeypatch.setenv("EMAIL_ENABLED", "true")
    monkeypatch.delenv("EMAIL_API_KEY", raising=False)
    monkeypatch.setenv("EMAIL_FROM", "TripPilot <noreply@example.com>")
    res1 = server.send_confirmation_email(tid, "john@gmail.com", bk_id)
    assert res1["ok"] is True and res1["data"]["email_status"] == "disabled"

    monkeypatch.setenv("EMAIL_API_KEY", "re_secret_123")
    monkeypatch.delenv("EMAIL_FROM", raising=False)
    res2 = server.send_confirmation_email(tid, "john@gmail.com", bk_id)
    assert res2["ok"] is True and res2["data"]["email_status"] == "disabled"
    assert mock_post.call_count == 0


def test_send_confirmation_email_success_single_and_whole_trip(monkeypatch):
    captured = []

    def fake_post(url, headers=None, json=None, timeout=None):
        captured.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        resp = MagicMock()
        resp.status_code = 200
        resp.is_success = True
        return resp

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setenv("EMAIL_ENABLED", "true")
    monkeypatch.setenv("EMAIL_API_KEY", "re_super_secret_key")
    monkeypatch.setenv("EMAIL_FROM", "TripPilot <noreply@example.com>")

    tid, bk_id, _ = _setup_trip_with_booking()
    bud_before = get_budget(tid)

    # Single booking
    res1 = server.send_confirmation_email(tid, "John.Doe@Gmail.com", bk_id)
    assert res1["ok"] is True
    assert res1["data"]["email_status"] == "sent"
    assert res1["data"]["to"] == "j***@gmail.com"
    assert "John.Doe@Gmail.com" not in json.dumps(res1)
    assert "re_super_secret_key" not in json.dumps(res1)
    assert captured[0]["json"]["subject"] == f"TripPilot confirmation: {tid}"
    assert get_budget(tid).spent == bud_before.spent

    # Whole trip (booking_id=None)
    res2 = server.send_confirmation_email(tid, "other@gmail.com")
    assert res2["ok"] is True
    assert res2["data"]["email_status"] == "sent"
    body_text = res2["data"]["confirmation_text"]
    assert "BUDGET" in body_text.upper()
    assert str(bud_before.reconciliation) in body_text or "spent" in body_text.lower()
    assert get_budget(tid).balanced is True

    # Data minimisation: raw email must NOT be in email_log
    logs = query("SELECT * FROM email_log WHERE trip_id=?", (tid,))
    assert len(logs) == 2
    for row in logs:
        assert "john.doe@gmail.com" not in (row["recipient_masked"] or "").lower()
        assert "other@gmail.com" not in (row["recipient_masked"] or "").lower()
        assert len(row["recipient_hash"]) == 64


@pytest.mark.parametrize("status_code", [400, 422, 500, 503])
def test_provider_4xx_5xx_returns_email_failed_with_fallback(monkeypatch, status_code):
    def fake_post(url, headers=None, json=None, timeout=None):
        resp = MagicMock()
        resp.status_code = status_code
        resp.is_success = False
        resp.text = "INTERNAL_PROVIDER_SECRET_ERROR_BODY"
        return resp

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setenv("EMAIL_ENABLED", "true")
    monkeypatch.setenv("EMAIL_API_KEY", "re_secret")
    monkeypatch.setenv("EMAIL_FROM", "TripPilot <noreply@example.com>")

    tid, bk_id, _ = _setup_trip_with_booking()
    bud_before = get_budget(tid)
    res = server.send_confirmation_email(tid, "user@gmail.com", bk_id)

    assert res["ok"] is False
    assert res["error_code"] == "EMAIL_FAILED"
    assert "INTERNAL_PROVIDER_SECRET_ERROR_BODY" not in res["message"]
    assert "confirmation_text" in res["data"]
    assert res["next_hint"]
    assert get_budget(tid).spent == bud_before.spent
    assert get_budget(tid).balanced is True


def test_provider_timeout_returns_email_failed_with_fallback(monkeypatch):
    def fake_post(url, headers=None, json=None, timeout=None):
        raise httpx.TimeoutException("timed out")

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setenv("EMAIL_ENABLED", "true")
    monkeypatch.setenv("EMAIL_API_KEY", "re_secret")
    monkeypatch.setenv("EMAIL_FROM", "TripPilot <noreply@example.com>")

    tid, bk_id, _ = _setup_trip_with_booking()
    bud_before = get_budget(tid)
    res = server.send_confirmation_email(tid, "user@gmail.com", bk_id)

    assert res["ok"] is False
    assert res["error_code"] == "EMAIL_FAILED"
    assert "confirmation_text" in res["data"]
    assert res["next_hint"]
    assert get_budget(tid).spent == bud_before.spent


@pytest.mark.parametrize("bad_email", [
    "user name@gmail.com",
    "user@gmail.com\nBcc:evil@x.com",
    "user@gmail.com\r\nSubject:hack",
    "a@b.com,c@d.com",
    "a@b.com;c@d.com",
    "a" * 290 + "@gmail.com",
    "not-an-email",
    "",
])
def test_invalid_email_addresses_rejected(monkeypatch, bad_email):
    mock_post = MagicMock(side_effect=AssertionError("Must not call network for invalid email"))
    monkeypatch.setattr(httpx, "post", mock_post)
    monkeypatch.setenv("EMAIL_ENABLED", "true")
    monkeypatch.setenv("EMAIL_API_KEY", "re_secret")
    monkeypatch.setenv("EMAIL_FROM", "TripPilot <noreply@example.com>")

    tid, bk_id, _ = _setup_trip_with_booking()
    res = server.send_confirmation_email(tid, bad_email, bk_id)
    assert res["ok"] is False
    assert res["error_code"] == "VALIDATION_ERROR"
    assert mock_post.call_count == 0


def test_rate_limits_duplicate_per_trip_per_recipient_and_global(monkeypatch):
    calls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append(1)
        resp = MagicMock()
        resp.status_code = 200
        resp.is_success = True
        return resp

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setenv("EMAIL_ENABLED", "true")
    monkeypatch.setenv("EMAIL_API_KEY", "re_secret")
    monkeypatch.setenv("EMAIL_FROM", "TripPilot <noreply@example.com>")

    tid, bk_id, bk2_id = _setup_trip_with_booking()

    # Duplicate within 10 min returns already_sent without calling provider again
    r1 = server.send_confirmation_email(tid, "dup@gmail.com", bk_id)
    r2 = server.send_confirmation_email(tid, "dup@gmail.com", bk_id)
    assert r1["ok"] is True and r1["data"]["email_status"] == "sent"
    assert r2["ok"] is True and r2["data"]["email_status"] == "already_sent"
    assert len(calls) == 1

    # Per-trip limit = 5 (already sent 1; send 4 more to distinct emails -> 5 total, 6th blocked)
    for i in range(4):
        ok_r = server.send_confirmation_email(tid, f"u{i}@gmail.com", bk_id)
        assert ok_r["ok"] is True
    over_trip = server.send_confirmation_email(tid, "u99@gmail.com", bk_id)
    assert over_trip["ok"] is False
    assert over_trip["error_code"] == "RATE_LIMITED"
    assert "get_confirmation_text" in over_trip["next_hint"]

    # Per-recipient 24h limit = 3 across different trips
    start = seed_start_date()
    for i in range(3):
        t_i = create_trip("Delhi", "Jaipur", start.isoformat(), (start + timedelta(days=2)).isoformat(), 40000, 1)["trip_id"]
        assert server.send_confirmation_email(t_i, "repeat@gmail.com")["ok"] is True
    t_4 = create_trip("Delhi", "Jaipur", start.isoformat(), (start + timedelta(days=2)).isoformat(), 40000, 1)["trip_id"]
    over_rec = server.send_confirmation_email(t_4, "repeat@gmail.com")
    assert over_rec["ok"] is False and over_rec["error_code"] == "RATE_LIMITED"

    # Global hourly limit configurable via env
    monkeypatch.setenv("EMAIL_MAX_GLOBAL_PER_HOUR", "5")
    t_5 = create_trip("Delhi", "Jaipur", start.isoformat(), (start + timedelta(days=2)).isoformat(), 40000, 1)["trip_id"]
    over_global = server.send_confirmation_email(t_5, "fresh@gmail.com")
    assert over_global["ok"] is False and over_global["error_code"] == "RATE_LIMITED"


def test_wrong_booking_for_trip_and_cancelled_booking(monkeypatch):
    captured = []

    def fake_post(url, headers=None, json=None, timeout=None):
        captured.append(json)
        resp = MagicMock()
        resp.status_code = 200
        resp.is_success = True
        return resp

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setenv("EMAIL_ENABLED", "true")
    monkeypatch.setenv("EMAIL_API_KEY", "re_secret")
    monkeypatch.setenv("EMAIL_FROM", "TripPilot <noreply@example.com>")

    tid1, bk1, _ = _setup_trip_with_booking()
    tid2, bk2, _ = _setup_trip_with_booking()

    wrong = server.send_confirmation_email(tid1, "user@gmail.com", bk2)
    assert wrong["ok"] is False and wrong["error_code"] == "NOT_FOUND"

    cancel_booking(tid1, bk1)
    res_cancel = server.send_confirmation_email(tid1, "user@gmail.com", bk1)
    assert res_cancel["ok"] is True
    txt = res_cancel["data"]["confirmation_text"]
    assert "CANCELLED" in txt.upper()
    assert "Refund" in txt
    assert "Fee" in txt or "fee" in txt.lower()


def test_html_escaping_of_special_characters(monkeypatch):
    captured = []

    def fake_post(url, headers=None, json=None, timeout=None):
        captured.append(json)
        resp = MagicMock()
        resp.status_code = 200
        resp.is_success = True
        return resp

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setenv("EMAIL_ENABLED", "true")
    monkeypatch.setenv("EMAIL_API_KEY", "re_secret")
    monkeypatch.setenv("EMAIL_FROM", "TripPilot <noreply@example.com>")

    tid, bk_id, st_id = _setup_trip_with_booking()
    with atomic() as cur:
        stay_id = cur.execute("SELECT item_id FROM bookings WHERE id=?", (st_id,)).fetchone()["item_id"]
        cur.execute("UPDATE stays SET name=? WHERE id=?", ('<script>alert("xss")</script> & Resort', stay_id))

    res = server.send_confirmation_email(tid, "user@gmail.com", st_id)
    assert res["ok"] is True
    html_body = captured[0]["html"]
    assert "<script>" not in html_body
    assert "&lt;script&gt;" in html_body
    assert "&amp;" in html_body


def test_25_concurrent_slow_emails_do_not_block_other_tools(monkeypatch):
    def slow_post(url, headers=None, json=None, timeout=None):
        time.sleep(0.15)
        resp = MagicMock()
        resp.status_code = 200
        resp.is_success = True
        return resp

    monkeypatch.setattr(httpx, "post", slow_post)
    monkeypatch.setenv("EMAIL_ENABLED", "true")
    monkeypatch.setenv("EMAIL_API_KEY", "re_secret")
    monkeypatch.setenv("EMAIL_FROM", "TripPilot <noreply@example.com>")
    monkeypatch.setenv("EMAIL_MAX_PER_TRIP", "50")

    tid, bk_id, _ = _setup_trip_with_booking()
    errors = []
    other_latencies = []

    def send_worker(i: int):
        try:
            r = server.send_confirmation_email(tid, f"conc{i}@gmail.com", bk_id)
            assert r["ok"] is True
        except Exception as e:
            errors.append(e)

    def other_worker():
        t0 = time.perf_counter()
        r = server.get_budget_status(tid)
        other_latencies.append(time.perf_counter() - t0)
        assert r["ok"] is True

    threads = [threading.Thread(target=send_worker, args=(i,)) for i in range(25)]
    threads.extend(threading.Thread(target=other_worker) for _ in range(5))
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert not errors
    assert max(other_latencies) < 0.25, f"Slow email blocked other tools: {other_latencies}"


def test_describe_capabilities_mentions_optional_email_and_under_6kb():
    res = server.describe_capabilities()
    assert res["ok"] is True
    raw = json.dumps(res, ensure_ascii=False).encode("utf-8")
    assert len(raw) < 6000
    assert list(res["data"].keys())[0] == "workflow"
    conf = res["data"]["limitations"]["confirmations"].lower()
    assert "email" in conf and "optional" in conf


def test_reset_demo_data_succeeds_after_email_log_write(monkeypatch):
    def fake_post(url, headers=None, json=None, timeout=None):
        resp = MagicMock()
        resp.status_code = 200
        resp.is_success = True
        return resp

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setenv("EMAIL_ENABLED", "true")
    monkeypatch.setenv("EMAIL_API_KEY", "re_secret")
    monkeypatch.setenv("EMAIL_FROM", "TripPilot <noreply@example.com>")

    tid, bk_id, _ = _setup_trip_with_booking()
    assert server.send_confirmation_email(tid, "user@gmail.com", bk_id)["ok"] is True
    reset_res = server.reset_demo_data()
    assert reset_res["ok"] is True

