# TripPilot — Complete Project Documentation

**SEED Hackathon 2026 · Sub-theme 01: No Screens**
**Repository:** `https://github.com/Ojas37/tripmcp` (branch: `master`)

---

## 1. Project Overview

**TripPilot** is a screenless, stateful travel-booking application exposed entirely through a **Model Context Protocol (MCP)** server. There is no web or mobile UI. Any MCP-compatible AI assistant (Claude, ChatGPT, MCP Inspector, etc.) connects to the `/mcp` endpoint over **Streamable HTTP** with zero authentication and plans, compares, books, modifies, and cancels an entire trip while reconciling every rupee against the stated budget.

### Core Principle
- **The AI is the interface; the server is the source of truth.**
- The server owns all trip state, inventory counters, pricing rules, and financial ledger entries.
- The AI never performs financial arithmetic or remembers state—it calls MCP tools and reads the server's structured responses.

---

## 2. Technology Stack

| Layer | Choice | Details |
|-------|--------|---------|
| Language | Python 3.10+ / 3.11+ | Type-annotated Python |
| MCP Framework | `fastmcp` (installed `4.1.8`) + `mcp` (`2.3.0`) | Streamable HTTP transport (`stateless_http=True`, `json_response=True`) |
| Database | SQLite 3 (`sqlite3`) | WAL mode, foreign keys enforced, `BEGIN IMMEDIATE` transactions |
| Validation | Pydantic v2 | Structured `ResponseEnvelope` and `BudgetInfo` |
| Testing | `pytest` + `fastmcp.Client` | Unit, ledger stress, MCP contract, and finale regression tests |
| Containerization | Docker (`python:3.11-slim`) | Persistent volume support at `/data` |

---

## 3. Architecture

```text
Judge's AI Assistant (Claude / ChatGPT / MCP Inspector)
        │  Streamable HTTP (stateless, JSON responses, no auth)
        ▼
Public HTTPS Endpoint  (/mcp  and  GET /health)
        │
        ▼
server.py  (FastMCP Tool Registration & Global Error Wrapper)
        │  thin wrappers — no business logic
        ▼
services/  (trip, search, booking, ledger, itinerary, split)
        │  all domain rules, scoring, atomic transactions
        ▼
db.py  (SQLite 3 · WAL mode · BEGIN IMMEDIATE · PRAGMA foreign_keys = ON)
```

---

## 4. Complete File & Folder Structure

```text
NoScreen/
├── .env.example                    # Environment variable template (DB_PATH, HOST, PORT, LOG_LEVEL, PUBLIC_DOMAIN)
├── .gitignore                      # Ignores __pycache__, .env, *.db, *.db-shm, *.db-wal, .pytest_cache, etc.
├── CLAUDE.md                       # Behavioral & engineering guidelines for the workspace
├── Dockerfile                      # Container build (python:3.11-slim, /data volume, port 8000)
├── PROJECT_DETAILS.md              # This comprehensive documentation file
├── PRD TripPilot, a No Screens travel MCP server.docx  # Original Product Requirements Document
├── README.md                       # Quick-start guide and overview
├── config.py                       # Single source of truth for constants, cities, pricing policies, error codes
├── db.py                           # SQLite connection singleton, 8-table DDL, WAL/FK pragmas, atomic() helper
├── helpers.py                      # format_inr(), city resolution, DB-safe ID generators, date/room helpers
├── models.py                       # Pydantic BudgetInfo, ResponseEnvelope, success_response(), error_response()
├── requirements.txt                # Python dependencies
├── seed.py                         # Deterministic seed data generator (seed=42, 8 cities, 120 days)
├── server.py                       # FastMCP server, 19 MCP tools, server instructions, HTTP /health route
├── services/
│   ├── __init__.py
│   ├── booking.py                  # Atomic book_item, change_booking, cancel_booking, get_booking, inventory guards
│   ├── itinerary.py                # On-the-fly day-by-day itinerary builder & conflict detection
│   ├── ledger.py                   # Append-only ledger, budget_guard(), get_budget(), independent _reconcile()
│   ├── search.py                   # Flight/stay/activity search, deterministic 0-100 scoring, compare_options
│   ├── split.py                    # P1 stretch: add_traveller() and split_costs() with settlement transfers
│   └── trip.py                     # create_trip, get_trip, update_trip, single-trip reset_trip
├── scripts/
│   └── finale_test.py              # Automated end-to-end hackathon finale regression script
└── tests/
    ├── conftest.py                 # Pytest autouse fresh_db fixture (isolated temp SQLite + seed per test)
    ├── test_booking.py             # 11 booking, inventory, refund, over-budget & atomic rollback tests
    ├── test_itinerary_and_split.py # 3 itinerary conflict & P1 cost-splitting tests
    ├── test_ledger.py              # 9 ledger, budget guard, idempotent cancel & 100-step stress tests
    ├── test_mcp_tools.py           # End-to-end MCP protocol Client test across lifecycle & double-cancel
    └── test_search.py              # 10 search, scoring determinism, preference & compare_options tests
```

---

## 5. Database Design (`db.py`)

### SQLite Configuration
Every connection executes:
- `PRAGMA journal_mode = WAL` (concurrent reads during writes)
- `PRAGMA foreign_keys = ON` (strict relational integrity)
- `PRAGMA busy_timeout = 5000` (5-second lock wait under concurrency)
- `PRAGMA synchronous = NORMAL`
- All write operations run inside `with atomic() as cur:` using `BEGIN IMMEDIATE` with automatic commit/rollback.

### Tables (8 Total)

1. **`trips`**
   - `id` (`TEXT PRIMARY KEY`, e.g., `TR-0001`), `origin`, `destination`, `start_date`, `end_date`, `budget` (`INTEGER CHECK(budget > 0)`), `traveller_count` (`INTEGER CHECK(traveller_count > 0)`), `preferences` (`TEXT` JSON), `created_at`.
2. **`flights`**
   - `id` (`TEXT PRIMARY KEY`, e.g., `FL-BOM-GOI-20261129-05`), `origin`, `destination`, `date`, `departure_time`, `arrival_time`, `airline`, `price_per_person` (`INTEGER CHECK(> 0)`), `seats_total`, `seats_left` (`INTEGER CHECK(>= 0)`), `tags` (JSON).
   - Index: `idx_flights_route_date(origin, destination, date)`.
3. **`stays`**
   - `id` (`TEXT PRIMARY KEY`, e.g., `ST-GOI-006`), `city`, `name`, `area`, `category` (`budget`/`mid`/`premium`), `price_per_night` (`INTEGER CHECK(> 0)`), `rating` (`REAL CHECK(1.0..5.0)`), `amenities` (JSON), `rooms_total`, `rooms_left` (`INTEGER CHECK(>= 0)`).
   - Index: `idx_stays_city(city)`.
4. **`activities`**
   - `id` (`TEXT PRIMARY KEY`, e.g., `AC-GOI-003`), `city`, `name`, `category`, `price_per_person` (`INTEGER CHECK(> 0)`), `duration_hours`, `slot` (`morning`/`afternoon`/`evening`/`full_day`), `available_days`, `spots_total`, `spots_left` (`INTEGER CHECK(>= 0)`), `rating`.
   - Index: `idx_activities_city(city, category)`.
5. **`bookings`**
   - `id` (`TEXT PRIMARY KEY`, e.g., `BK-0001`), `trip_id` (`REFERENCES trips(id)`), `item_type` (`flight`/`stay`/`activity`), `item_id`, `status` (`active`/`cancelled`/`replaced`), `price` (`INTEGER CHECK(>= 0)` — total group price), `traveller_count`, `check_in`, `check_out`, `date`, `parent_booking_id` (`REFERENCES bookings(id)`), `created_at`.
   - Index: `idx_bookings_trip(trip_id, status)`.
6. **`ledger_entries`** *(append-only — never updated or deleted)*
   - `id` (`INTEGER PRIMARY KEY AUTOINCREMENT`), `trip_id` (`REFERENCES trips(id)`), `booking_id` (`REFERENCES bookings(id)`), `kind` (`charge`/`refund`/`fee`), `amount` (`INTEGER CHECK(> 0)`), `note`, `created_at`.
   - Index: `idx_ledger_trip(trip_id)`.
7. **`travellers`** *(P1)*
   - `id`, `trip_id` (`REFERENCES trips(id)`), `name`, `preferences` (JSON).
   - Index: `idx_travellers_trip(trip_id)`.
8. **`booking_participants`** *(P1)*
   - `booking_id`, `traveller_id`, `share_weight`, `PRIMARY KEY (booking_id, traveller_id)`.

---

## 6. Seed Data (`seed.py`)

Generated deterministically with `SEED_RANDOM_SEED = 42` for **8 Indian cities** (`BOM` Mumbai, `DEL` Delhi, `BLR` Bengaluru, `GOI` Goa, `JAI` Jaipur, `COK` Kochi, `UDR` Udaipur, `MNL` Manali):
- **Flights:** Bidirectional across all 56 city pairs for **120 days** ahead (`29,766` flight rows verified in DB), with varied departure times (`05:30` red-eye/cheap through `23:00`) and price tiers (`cheap`, `mid`, `mid_high`, `premium`).
- **Stays:** 8–10 hotels per city across `budget`, `mid`, and `premium` tiers and `beachfront`, `city_centre`, and `near_airport` areas.
- **Activities:** 10–12 activities per city across `beach`, `water_sports`, `culture`, `food`, `nature`, `adventure`, and `wellness`.

---

## 7. Financial Ledger, Policies & Business Logic

### Money & Reconciliation Rules (`services/ledger.py`)
- **Integer Rupees Only:** No floating-point numbers stored or returned for money. Formatted with Indian digit grouping via `format_inr()` (e.g., `₹1,23,456`).
- **Append-Only Ledger:** Every charge, refund, or fee inserts a positive `amount` row into `ledger_entries`.
- **Primary Calculation:**
  - `spent = SUM(charge) + SUM(fee) - SUM(refund)`
  - `remaining = budget - spent`
- **Independent Cross-Check (`_reconcile`):** Runs on **every** response:
  - `cross_total = SUM(active booking prices) + SUM(booked_price - refunded for cancelled/replaced bookings) + SUM(fee entries)`
  - `balanced = (cross_total == spent)`
- **Budget Guard (`budget_guard`):** Rejects any booking or net-positive change that exceeds `remaining` with `OVER_BUDGET` and the exact shortfall, unless `allow_over_budget=True` is explicitly passed.

### Pricing, Room & Policy Rules (`config.py`, `services/booking.py`)
- **Flights:** `price_per_person × traveller_count`. Cancel refund: **80%** (flat, timing-independent). Change fee: **₹500 per traveller** + fare difference.
- **Stays:** `price_per_night × nights × rooms`, where `rooms = ceil(traveller_count / 2)` (1 room per 2 guests). Cancel refund: **90%**. Date/stay change fee: **₹0** (price difference only).
- **Activities:** `price_per_person × traveller_count`. Cancel refund: **100%** (full refund). Change fee: **₹0**.
- **Traveller Count Updates (`update_trip`):** Atomically reprices all active bookings in one `BEGIN IMMEDIATE` transaction (refunds old price + charges new price with **₹0 change fee**), checks inventory and budget guard, and rolls back everything if any item fails.
- **Same-Day / One-Way Trips:** `create_trip` allows `start_date == end_date` for same-day one-way trips (stays still require `check_out > check_in`).
- **Preference Vocabulary:** `beaches`, `beachfront`, `pool`, `spa`, `wifi`, `near_airport`, `city_centre`, `culture`, `nature`, `water_sports`, `adventure`, `food`, `wellness`, `budget`, `premium`, `early_flights`, `red_eye`. Unsupported preference keywords emit `warnings` in search responses.
- **Atomic Operations:** `book_item`, `change_booking`, and `cancel_booking` execute inventory updates (`WHERE seats_left/rooms_left/spots_left >= ?`), booking status updates, and ledger inserts inside a single `BEGIN IMMEDIATE` transaction.
- **Idempotent Cancellation:** Calling `cancel_booking` on an already `cancelled` or `replaced` booking returns `ALREADY_CANCELLED` with zero ledger or inventory side effects.

### Recommendation Scoring (`services/search.py`)
Deterministic 0–100 scoring (no backend LLM needed):
- **Flights:** `40%` price fit + `35%` preference match + `25%` time convenience.
- **Stays:** `35%` price fit + `25%` preference match + `25%` rating + `15%` location convenience.
- **Activities:** `25%` price fit + `40%` preference match + `20%` rating + `15%` slot convenience.
- Returns `tags` (`cheapest`, `best_value`, `no_early_flight`, `beachfront`, `best_rated`), plain-English `reason` explanations, and explicit cancellation/change policy text.

### Itinerary & Conflict Detection (`services/itinerary.py`)
Computes day-by-day schedules on the fly from active bookings and emits warnings for:
- Missing return flight
- Uncovered accommodation nights
- Multiple activities in the same time slot on the same day
- Activities scheduled outside booked stay dates

---

## 8. MCP Server & Tools (`server.py`)

### Endpoints
- **MCP Endpoint:** `/mcp` via `streamable-http` (`stateless_http=True`, `json_response=True`, no login/API key/token).
- **Host/Origin Protection:** Automatically whitelists `PUBLIC_DOMAIN` in `allowed_hosts` when set, or disables `host_origin_protection` (`False`) when `PUBLIC_DOMAIN` is unset.
- **HTTP Health Route:** `GET /health` returns HTTP `200` with `{"status":"healthy","flights_in_db":29766}`.

### Standard Response Envelope (`models.py`)
Every tool returns:
```json
{
  "ok": true,
  "message": "Plain English summary",
  "data": { },
  "budget": {
    "total": 60000,
    "spent": 14000,
    "remaining": 46000,
    "over_budget": false,
    "reconciliation": "₹60,000 = ₹14,000 spent + ₹46,000 remaining",
    "balanced": true
  },
  "warnings": [],
  "next_hint": "Suggested next step for the AI",
  "error_code": null
}
```
All exceptions are caught by `_wrap()` and converted to structured error envelopes (`NOT_FOUND`, `SOLD_OUT`, `OVER_BUDGET`, `ALREADY_CANCELLED`, `ALREADY_ACTIVE`, `INVALID_DATE`, `UNSUPPORTED_ROUTE`, `VALIDATION_ERROR`, `INTERNAL_ERROR`) — never raw stack traces.

### Registered MCP Tools (22 Total)

| Priority | Tool Name | Mutates State | Purpose |
|----------|-----------|---------------|---------|
| P0 | `health_check` | No | Server, DB, flight count, and uptime check |
| P0 | `describe_capabilities` | No | Supported cities, 120-day IST date range, policies, limitations, and tool overview |
| P0 | `create_trip` | Yes | Create trip + return `trip_id` and suggested budget split (supports `start_date == end_date`) |
| P0 | `update_trip` | Yes | Update budget, dates, preferences, or `traveller_count` (atomically reprices active bookings, no change fee) |
| P0 | `search_flights` | No | Ranked flight search with scores, tags, reasons, `group_fit`, and preference/off-route warnings |
| P0 | `search_stays` | No | Ranked hotel search with room calculation, reasons, `group_fit`, and preference/off-route warnings |
| P0 | `search_activities` | No | Ranked activity search by city/category/date with `group_fit` and preference/off-route warnings |
| P0 | `compare_options` | No | Side-by-side comparison of 2–4 same-type items |
| P0 | `book_item` | Yes | Book flight, stay, or activity with inventory + budget guard |
| P0 | `change_booking` | Yes | Atomic swap or date move (refund old + charge new + fee) |
| P0 | `cancel_booking` | Yes | Policy-based refund + inventory release (idempotent) |
| P0 | `shift_trip` | Yes | Atomically move trip dates and all active bookings by `N` days (full rollback on failure) |
| P0 | `get_booking` | No | Inspect a single booking and its ledger entries |
| P0 | `get_budget_status` | No | Fast budget + reconciliation check |
| P0 | `get_trip_summary` | No | Full active bookings, compact cancelled/replaced summaries, last 15 ledger entries + totals, itinerary, reconciliation |
| P0 | `get_itinerary` | No | Day-by-day schedule with conflict warnings |
| P0 | `reset_trip` | Yes | Reset a single `trip_id` (isolated from other sessions) |
| Demo | `reset_demo_data` | Yes | Wipes all trips and restores initial seed state (testing/demo only) |
| P1 | `add_traveller` | Yes | Register a named traveller with individual preferences (warns if count > `trip.traveller_count`) |
| P1 | `set_traveller_preferences` | Yes | Update an individual traveller's likes/dislikes |
| P1 | `split_costs` | No | Equal cost split with remainder-to-payer rounding and transfers |
| P2 | `get_confirmation_text` | No | Formatted plain-text booking confirmation (sends no email) |
| Optional | `send_confirmation_email` | Logs hash/mask | Optional HTTPS confirmation email (`Resend`), rate-limited and privacy-preserving; falls back to confirmation text when disabled or on failure |

### Known Limitations
- **Open Access by Design:** No authentication on `/mcp`.
- **Simulated Data:** 24 Indian cities grouped by type (`beach`, `hill`, `heritage`, `spiritual`, `nature`, `metro`), rolling 90-day IST window, flat timing-independent policies, 1 room per 2 guests.
- **Confirmations & Optional Email:** `get_confirmation_text` returns plain text only. `send_confirmation_email` is disabled by default (`EMAIL_ENABLED=false`) and falls back to text. When enabled (`EMAIL_PROVIDER=resend`, `EMAIL_API_KEY`, `EMAIL_FROM`, `EMAIL_TIMEOUT_SECONDS=4`), it uses a fixed HTML-escaped template, enforces rate limits (`5`/trip, `3`/recipient/24h, `60`/hour globally, `10`-min duplicate window), and stores only a SHA-256 hash + masked address in `email_log` (no raw addresses). **Note to check:** providers like Resend may restrict recipients until a sender domain is verified.
- **Runtime:** Single Uvicorn worker (`workers=1`) with SQLite; free hosting tiers can sleep or lose ephemeral data—use an always-on plan with a persistent disk at `/data` for the finale.

---

## 9. Tests Implemented & Observed Results

### A. Pytest Suite (`python -m pytest tests/ -v`)
**Result: `34 passed in 85.52s`** (0 failed, 0 skipped):

- **`tests/test_booking.py` (11 passed):**
  - `test_book_flight_decrements_seats`
  - `test_cancel_flight_restores_seats`
  - `test_book_stay_decrements_rooms`
  - `test_book_activity_decrements_spots`
  - `test_sold_out_raises_error`
  - `test_over_budget_raises_error`
  - `test_allow_over_budget_succeeds`
  - `test_already_active_error`
  - `test_change_is_atomic_rollback`
  - `test_flight_refund_policy`
  - `test_activity_full_refund`
- **`tests/test_itinerary_and_split.py` (3 passed):**
  - `test_itinerary_builds_and_detects_missing_return_flight`
  - `test_itinerary_detects_same_slot_activity_conflict`
  - `test_split_costs_equal_with_remainder`
- **`tests/test_ledger.py` (9 passed):**
  - `test_budget_starts_at_zero_spent`
  - `test_charge_decrements_remaining`
  - `test_cancel_refund_reconciles`
  - `test_double_cancel_is_idempotent`
  - `test_budget_guard_rejects_over_budget`
  - `test_budget_guard_allows_exact_budget`
  - `test_reconciliation_after_change`
  - `test_no_floats_in_ledger`
  - `test_stress_reconciliation` (100 random book/cancel steps checking `balanced` every step)
- **`tests/test_mcp_tools.py` (1 passed):**
  - `test_mcp_full_lifecycle` (FastMCP `Client(server.mcp)` testing `list_tools`, `health_check`, `describe_capabilities`, `create_trip`, `search_flights`, `book_item`, `get_confirmation_text`, double `cancel_booking` idempotency, `get_trip_summary`, `reset_trip`)
- **`tests/test_search.py` (10 passed):**
  - `test_search_flights_returns_results`
  - `test_search_flights_sorted_by_score`
  - `test_early_flight_penalised_with_dislike`
  - `test_search_stays_returns_results`
  - `test_beachfront_scored_higher_with_beach_like`
  - `test_search_activities_returns_results`
  - `test_unsupported_city_raises_error`
  - `test_compare_options_valid`
  - `test_compare_mixed_types_raises_error`
  - `test_scores_deterministic`

### B. Automated Finale Regression (`python scripts/finale_test.py --runs 20`)
**Result: `ALL 20 RUN(S) PASSED ✓`**
- Simulates the exact hackathon finale script on a persistent SQLite DB 20 consecutive times:
  1. Creates a 4-day Mumbai → Goa trip for 2 travellers (`budget = ₹60,000`, `likes = ["beaches"]`, `dislikes = ["early_flights"]`).
  2. Searches and books the top-scored flight (`₹8,200`) and beachfront stay (`₹12,800`).
  3. **Change 1:** Swaps to a cheaper hotel (`₹4,800`).
  4. Books a water sports activity (`₹3,000`).
  5. **Change 2:** Moves flight and stay dates one day later.
  6. Cancels the water sports activity and verifies `100%` refund (`₹3,000`).
  7. Verifies final reconciliation (`₹60,000 = ₹14,000 spent + ₹46,000 remaining`, `balanced=True`).
  8. Calls `reset_trip(trip_id)` and confirms `spent == 0` and `balanced=True`.

### C. Live Streamable HTTP Verification (`server.py` on port `8011`)
- `GET http://127.0.0.1:8011/health` → `200` (`{"status":"healthy","flights_in_db":29766}`)
- `fastmcp.Client("http://127.0.0.1:8011/mcp")`:
  - `list_tools()` → `19` tools returned
  - `call_tool("health_check", {})` → `ok: true`, `"TripPilot server is healthy and ready."`

---

## 10. Bugs Caught & Fixed During Testing

1. **DB ID Collision Across Restarts/Runs:** `generate_trip_id()` and `generate_booking_id()` initially used only an in-memory counter, causing `UNIQUE constraint failed: trips.id` on run 2 of `finale_test.py`. Fixed in `helpers.py` by querying `COALESCE(MAX(CAST(SUBSTR(id, 4) AS INTEGER)), 0)` from SQLite.
2. **Invalid `host_origin_protection` Value:** FastMCP `4.1.8` raises `ValueError: host_origin_protection must be True, False, or 'auto'.` when passed `"off"`. Fixed in `server.py` to pass `False` when `PUBLIC_DOMAIN` is unset.
3. **Async Test Runner Compatibility:** `tests/test_mcp_tools.py` used `@pytest.mark.asyncio` without `pytest-asyncio` installed. Switched to `asyncio.run(...)` so the full suite runs cleanly with standard `pytest`.

---

## 11. Deployment & Submission Checklist

- **Local Run:** `python server.py` → MCP at `http://localhost:8000/mcp`, health at `http://localhost:8000/health`.
- **Docker:** `docker build -t trippilot .` and `docker run -p 8000:8000 -v trippilot_data:/data -e PUBLIC_DOMAIN=<your-domain> trippilot`.
- **Pre-Finale Steps:**
  - [ ] Deploy to Railway or Render with persistent `/data` volume and `PUBLIC_DOMAIN` env var.
  - [ ] Verify `https://<your-domain>/health` and `https://<your-domain>/mcp` from an external network (phone hotspot).
  - [ ] Test full finale flow with Claude / ChatGPT and MCP Inspector against the public URL.
  - [ ] Share `https://github.com/Ojas37/tripmcp` with `tech@seedglobaleducation.com`.
  - [ ] Book and attend the mandatory mentor call and submit slides/demo video on the Google Form.
