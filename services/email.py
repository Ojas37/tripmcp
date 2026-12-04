"""Optional email confirmation service — fixed template, rate-limited, privacy-preserving."""

import hashlib
import html
import logging
import re
from abc import ABC, abstractmethod
from datetime import datetime, timedelta
from typing import Optional

import httpx

from config import ErrorCode, REFUND_RATE, get_email_config
from db import atomic, query_one
from helpers import format_inr
from services.booking import get_all_bookings, get_booking
from services.itinerary import build_itinerary
from services.ledger import get_budget
from services.trip import get_trip

logger = logging.getLogger("trippilot.email")

_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")


class EmailError(Exception):
    def __init__(self, error_code: str, message: str, next_hint: str = ""):
        self.error_code = error_code
        self.message = message
        self.next_hint = next_hint
        super().__init__(message)


class EmailProvider(ABC):
    """Small provider interface so another HTTPS email API can be swapped in."""

    @abstractmethod
    def send(
        self,
        *,
        api_key: str,
        from_addr: str,
        to_email: str,
        subject: str,
        text_body: str,
        html_body: str,
        timeout_seconds: float,
    ) -> tuple[bool, str]:
        """Send an email. Returns (ok, short_plain_error_reason)."""


class ResendProvider(EmailProvider):
    """Resend HTTPS API provider via httpx (no SMTP)."""

    ENDPOINT = "https://api.resend.com/emails"

    def send(
        self,
        *,
        api_key: str,
        from_addr: str,
        to_email: str,
        subject: str,
        text_body: str,
        html_body: str,
        timeout_seconds: float,
    ) -> tuple[bool, str]:
        try:
            resp = httpx.post(
                self.ENDPOINT,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "from": from_addr,
                    "to": [to_email],
                    "subject": subject,
                    "text": text_body,
                    "html": html_body,
                },
                timeout=timeout_seconds,
            )
            if resp.is_success:
                return True, ""
            return False, f"Email provider rejected the request (HTTP {resp.status_code})."
        except httpx.TimeoutException:
            return False, "Email provider request timed out."
        except httpx.HTTPError:
            return False, "Network error while contacting email provider."
        except Exception:
            return False, "Unexpected error while sending email."


def get_provider(name: str) -> EmailProvider:
    if name == "resend":
        return ResendProvider()
    raise EmailError(
        ErrorCode.EMAIL_FAILED,
        f"Unsupported email provider '{name}'.",
        next_hint="Use get_confirmation_text to view your confirmation in chat.",
    )


def validate_and_normalize_email(to_email: str) -> str:
    """Validate single email address (RFC-style, max 254 chars, no header-injection chars)."""
    if not isinstance(to_email, str):
        raise EmailError(ErrorCode.VALIDATION_ERROR, "Email address must be a string.")
    if any(ch in to_email for ch in ("\r", "\n", ",", ";", "<", ">")) or any(ch.isspace() for ch in to_email):
        raise EmailError(
            ErrorCode.VALIDATION_ERROR,
            "Invalid email address: provide a single address with no spaces, commas, or line breaks.",
        )
    addr = to_email.strip().lower()
    if not addr or len(addr) > 254 or not _EMAIL_RE.match(addr):
        raise EmailError(
            ErrorCode.VALIDATION_ERROR,
            "Invalid email address format or length (max 254 characters).",
        )
    return addr


def mask_email(addr: str) -> str:
    """Return privacy-safe masked email like j***@gmail.com."""
    local, domain = addr.split("@", 1)
    return f"{local[0]}***@{domain}"


def hash_email(addr: str) -> str:
    """Return SHA-256 hex digest of lowercased email address."""
    return hashlib.sha256(addr.lower().encode("utf-8")).hexdigest()


def _format_booking_lines(bk: dict, trip: dict) -> list[str]:
    item_name = bk.get("item_name", bk["item_id"])
    status_emoji = "✓" if bk["status"] == "active" else "✗"
    lines = [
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
    if bk["status"] in ("cancelled", "replaced"):
        rate = REFUND_RATE.get(bk["item_type"], 0.0)
        refund_amt = bk.get("refund_amount", int(bk["price"] * rate))
        fee_kept = bk["price"] - refund_amt
        lines.append(f"Refund       : {format_inr(refund_amt)}")
        lines.append(f"Fee Kept     : {format_inr(fee_kept)}")
    return lines


def _build_confirmation_payload(trip_id: str, booking_id: Optional[str]) -> tuple[str, str, str]:
    """Build (subject, text_body, html_body) from server-stored records only."""
    trip = get_trip(trip_id)
    bud = get_budget(trip_id)
    subject = f"TripPilot confirmation: {trip_id}"

    if booking_id is not None:
        bk = get_booking(trip_id, booking_id)
        lines = [
            "═══════════════════════════════════════",
            "       TRIPPILOT BOOKING CONFIRMATION",
            "═══════════════════════════════════════",
            *_format_booking_lines(bk, trip),
            "═══════════════════════════════════════",
            "Note: This is a simulated booking. No real payment processed.",
        ]
    else:
        active, cancelled = get_all_bookings(trip_id)
        days, it_warnings = build_itinerary(trip_id)

        lines = [
            "═══════════════════════════════════════",
            "        TRIPPILOT TRIP CONFIRMATION",
            "═══════════════════════════════════════",
            f"Trip ID      : {trip_id}",
            f"Route        : {trip['origin']} to {trip['destination']}",
            f"Dates        : {trip['start_date']} to {trip['end_date']}",
            f"Travellers   : {trip['traveller_count']}",
            "",
            "--- BUDGET ---",
            f"Total        : {format_inr(bud.total)}",
            f"Spent        : {format_inr(bud.spent)}",
            f"Remaining    : {format_inr(bud.remaining)}",
            f"Reconciled   : {bud.reconciliation}",
            "",
            f"--- ACTIVE BOOKINGS ({len(active)}) ---",
        ]
        if not active:
            lines.append("No active bookings yet.")
        for b in active:
            lines.extend(_format_booking_lines(b, trip))
            lines.append("---------------------------------------")

        if cancelled:
            lines.append("")
            lines.append(f"--- CANCELLED / REPLACED ({len(cancelled)}) ---")
            for b in cancelled:
                lines.extend(_format_booking_lines(b, trip))
                lines.append("---------------------------------------")

        lines.append("")
        lines.append("--- ITINERARY SUMMARY ---")
        for d in days:
            items = []
            for f in d["flights"]:
                items.append(f"Flight {f['name']}")
            for s in d["check_in"]:
                items.append(f"Check-in {s['name']}")
            for a in d["activities"]:
                items.append(f"Activity {a['name']} ({a['slot']})")
            for s in d["check_out"]:
                items.append(f"Check-out {s['name']}")
            summary = ", ".join(items) if items else "No scheduled items"
            lines.append(f"Day {d['day_number']} ({d['date']}): {summary}")
        if it_warnings:
            lines.append("Warnings: " + " | ".join(it_warnings))

        lines.append("═══════════════════════════════════════")
        lines.append("Note: This is a simulated booking. No real payment processed.")

    text_body = "\n".join(lines)
    escaped_pre = html.escape(text_body, quote=True)
    escaped_title = html.escape(subject, quote=True)
    html_body = (
        f"<!DOCTYPE html><html><body>"
        f"<h2>{escaped_title}</h2>"
        f"<pre style=\"font-family:monospace;white-space:pre-wrap;\">{escaped_pre}</pre>"
        f"</body></html>"
    )
    return subject, text_body, html_body


def send_confirmation_email(trip_id: str, to_email: str, booking_id: Optional[str] = None) -> dict:
    """Validate, enforce rate limits, and send confirmation email outside any DB lock."""
    addr = validate_and_normalize_email(to_email)
    masked = mask_email(addr)
    addr_hash = hash_email(addr)
    cfg = get_email_config()
    bk_key = booking_id or ""

    # Phase 1: DB reads & template build (no write lock held)
    subject, text_body, html_body = _build_confirmation_payload(trip_id, booking_id)

    if not cfg["enabled"] or not cfg["api_key"] or not cfg["from_addr"]:
        return {
            "ok": True,
            "email_status": "disabled",
            "message": "Email sending is not enabled on this server; here is the confirmation text instead.",
            "data": {
                "email_status": "disabled",
                "to": masked,
                "subject": subject,
                "confirmation_text": text_body,
            },
        }

    now = datetime.utcnow()
    now_iso = now.isoformat()
    dup_cutoff = (now - timedelta(seconds=cfg["duplicate_window_seconds"])).isoformat()
    day_cutoff = (now - timedelta(hours=24)).isoformat()
    hour_cutoff = (now - timedelta(hours=1)).isoformat()

    # Duplicate check (10 min window)
    dup = query_one(
        "SELECT id FROM email_log WHERE trip_id=? AND booking_id=? AND recipient_hash=? "
        "AND status='sent' AND sent_at >= ? LIMIT 1",
        (trip_id, bk_key, addr_hash, dup_cutoff),
    )
    if dup:
        return {
            "ok": True,
            "email_status": "already_sent",
            "message": f"Confirmation email was already sent recently to {masked}.",
            "data": {
                "email_status": "already_sent",
                "to": masked,
                "subject": subject,
                "confirmation_text": text_body,
            },
        }

    # Rate limits
    trip_cnt = query_one(
        "SELECT COUNT(*) AS c FROM email_log WHERE trip_id=? AND status='sent'",
        (trip_id,),
    )["c"]
    if trip_cnt >= cfg["max_per_trip"]:
        raise EmailError(
            ErrorCode.RATE_LIMITED,
            f"Per-trip email limit ({cfg['max_per_trip']}) reached for trip {trip_id}.",
            next_hint="Use get_confirmation_text to view the confirmation in chat.",
        )

    rec_cnt = query_one(
        "SELECT COUNT(*) AS c FROM email_log WHERE recipient_hash=? AND status='sent' AND sent_at >= ?",
        (addr_hash, day_cutoff),
    )["c"]
    if rec_cnt >= cfg["max_per_recipient_24h"]:
        raise EmailError(
            ErrorCode.RATE_LIMITED,
            f"Daily email limit ({cfg['max_per_recipient_24h']}) reached for {masked}.",
            next_hint="Use get_confirmation_text to view the confirmation in chat.",
        )

    glob_cnt = query_one(
        "SELECT COUNT(*) AS c FROM email_log WHERE status='sent' AND sent_at >= ?",
        (hour_cutoff,),
    )["c"]
    if glob_cnt >= cfg["max_global_per_hour"]:
        raise EmailError(
            ErrorCode.RATE_LIMITED,
            "Global hourly email limit reached on this server. Please try again later.",
            next_hint="Use get_confirmation_text to view the confirmation in chat.",
        )

    # Phase 2: External HTTPS call — ZERO DB locks held here!
    provider = get_provider(cfg["provider"])
    ok_send, err_reason = provider.send(
        api_key=cfg["api_key"],
        from_addr=cfg["from_addr"],
        to_email=addr,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        timeout_seconds=cfg["timeout_seconds"],
    )

    # Phase 3: Short atomic() write to record send log (never stores raw address)
    log_status = "sent" if ok_send else "failed"
    with atomic() as cur:
        cur.execute(
            "INSERT INTO email_log (trip_id, booking_id, sent_at, status, recipient_hash, recipient_masked) "
            "VALUES (?,?,?,?,?,?)",
            (trip_id, bk_key, now_iso, log_status, addr_hash, masked),
        )

    if not ok_send:
        return {
            "ok": False,
            "error_code": ErrorCode.EMAIL_FAILED,
            "message": f"{err_reason} Returning the confirmation text instead.",
            "data": {
                "email_status": "failed",
                "to": masked,
                "subject": subject,
                "confirmation_text": text_body,
            },
            "next_hint": "Show the confirmation text to the user or use get_confirmation_text.",
        }

    return {
        "ok": True,
        "email_status": "sent",
        "message": f"Confirmation email sent to {masked}.",
        "data": {
            "email_status": "sent",
            "to": masked,
            "subject": subject,
            "confirmation_text": text_body,
        },
    }
