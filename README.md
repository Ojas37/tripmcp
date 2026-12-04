# TripPilot

**AI-powered, screenless travel booking server for SEED Hackathon 2026 — Sub-theme 01: No Screens.**

A judge connects their AI assistant to the public MCP endpoint and plans, compares, books, modifies, and cancels a full trip by talking — no UI, no login, no screens.

## Public MCP Endpoint

```text
https://<your-domain>/mcp
```

- **Transport:** Streamable HTTP (`stateless_http=True`, `json_response=True`)
- **Authentication:** None (open public endpoint, no API key/token/login)
- **Health Check:** `GET https://<your-domain>/health` → `{"status":"healthy","db":true,"seeded":true}`

### Connecting From AI Clients

- **Claude (Custom Connector) / ChatGPT (MCP Connector):** Add connector URL `https://<your-domain>/mcp` with **No Authentication**.
- **MCP Inspector:**
  ```bash
  npx @modelcontextprotocol/inspector
  ```
  Select **Streamable HTTP**, enter `https://<your-domain>/mcp` (or `http://localhost:8000/mcp` locally), and click **Connect**.

---

## Quick Start (Local)

```bash
pip install -r requirements.txt
python server.py
```

Server starts on `http://0.0.0.0:8000` (MCP at `http://localhost:8000/mcp`, health at `http://localhost:8000/health`).

---

## MCP Tools (23 Total)

### P0 Core (17 tools)

| Tool | Purpose |
|---|---|
| `health_check` | Server status, DB health, supported cities, uptime |
| `describe_capabilities` | Workflow, 24 destinations grouped by type, 90-day IST date window, policies, and limitations |
| `create_trip` | Create a trip (`origin`, `destination`, dates, `budget`, `traveller_count`, `likes`, `dislikes`) |
| `update_trip` | Update budget, dates, preferences, or `traveller_count` (atomically reprices active bookings with no change fee) |
| `search_flights` | Ranked flights with 0–100 score, tags, plain-English `reason`, `group_fit`, and off-route/preference warnings |
| `search_stays` | Ranked stays with room rule (`ceil(travellers/2)`), score, `reason`, `group_fit`, and off-route/preference warnings |
| `search_activities` | Ranked activities by city/category/date with score, `reason`, `group_fit`, and off-route/preference warnings |
| `compare_options` | Side-by-side comparison of 2–4 same-type items |
| `book_item` | Book flight/stay/activity with route/city/date/inventory/budget guards |
| `change_booking` | Atomic swap or date move (auto-resolves same-airline flight on `new_date`) |
| `cancel_booking` | Policy-based refund + inventory release (idempotent `ALREADY_CANCELLED`) |
| `shift_trip` | Atomically move trip dates and all active bookings by `N` days (full rollback on failure) |
| `get_booking` | Inspect one booking and its ledger entries |
| `get_trip_summary` | Trip details, full active bookings, compact cancelled/replaced summaries, last 15 ledger lines + totals, itinerary, and reconciliation |
| `get_itinerary` | Day-by-day schedule with conflict warnings |
| `get_budget_status` | Fast budget + reconciliation check |
| `reset_trip` | Reset a single `trip_id` (isolated from other sessions) |

### Testing / Admin (1 tool)

| Tool | Purpose |
|---|---|
| `reset_demo_data` | **Testing only:** wipes all trips and restores the full seed state |

### P1 Stretch (3 tools)

| Tool | Purpose |
|---|---|
| `add_traveller` | Register a named traveller with individual likes/dislikes |
| `set_traveller_preferences` | Update an individual traveller's likes/dislikes (`group_fit` updates in searches) |
| `split_costs` | Split net trip spending evenly across registered travellers with minimal transfers |

### P2 / Optional (2 tools)

| Tool | Purpose |
|---|---|
| `get_confirmation_text` | Plain-text booking confirmation (sends no email) |
| `send_confirmation_email` | Optional fixed-template confirmation email via HTTPS API (`Resend`); falls back to confirmation text when disabled or on failure |

---

## Budget, Ledger & Policies

- **Integer Rupees Only:** No floating-point money values anywhere.
- **Append-Only Ledger:** Every `charge`, `refund`, and `fee` is appended to `ledger_entries`.
- **Reconciliation on Every Response:** `total = spent + remaining`, cross-checked against `active bookings + unrefunded cancelled/replaced fees + change fees` (`balanced: true`).
- **Cancellation Refunds:** Flights `80%` · Stays `90%` · Activities `100%` (flat policy, independent of days before departure).
- **Change Fees:** Flights `₹500/traveller` + fare difference · Stays `₹0` (price diff only) · Activities `₹0` · Updating `traveller_count` via `update_trip` has `₹0` change fee (refunds old price + charges new price atomically).
- **Room Rule:** 1 room per 2 guests (`ceil(traveller_count / 2)`).
- **Supported Cities (24 Indian Cities):**
  - *Beach:* Goa (`GOI`), Kochi (`COK`), Port Blair (`IXZ`)
  - *Hill:* Manali (`MNL`), Shimla (`SML`), Darjeeling (`DJL`), Munnar (`MNR`), Ooty (`OTY`)
  - *Heritage:* Jaipur (`JAI`), Udaipur (`UDR`), Agra (`AGR`), Mysuru (`MYQ`), Ahmedabad (`AMD`)
  - *Spiritual:* Varanasi (`VNS`), Rishikesh (`RSH`), Amritsar (`ATQ`)
  - *Nature:* Leh (`LEH`)
  - *Metro:* Mumbai (`BOM`), Delhi (`DEL`), Bengaluru (`BLR`), Hyderabad (`HYD`), Chennai (`MAA`), Kolkata (`CCU`), Pune (`PNQ`)
  - Supports aliases (`Bombay`, `Panjim`, `Bangalore`, `Calcutta`, `Madras`, `Mysore`, `Banaras`, etc.), `difflib` fuzzy matching (`Banglore` → Bengaluru), and helpful `UNSUPPORTED_ROUTE` suggestions for regions (`Kerala`, `Himachal`, `Ladakh`, `Andaman`) or foreign cities (`Bali`, `Paris`).
- **Preference Vocabulary:** `beaches`, `beachfront`, `pool`, `spa`, `wifi`, `near_airport`, `city_centre`, `culture`, `nature`, `water_sports`, `adventure`, `food`, `wellness`, `budget`, `premium`, `early_flights`, `red_eye`. Unrecognized keywords trigger a `warnings` note in search responses rather than being silently dropped.

---

## Known Limitations

- **Open Access by Design:** Zero authentication on `/mcp`; any caller can access or reset demo state (`reset_demo_data` is kept intentionally for hackathon/demo resets).
- **Simulated Inventory & Window:** Deterministic seeded data (`seed=42`) for 24 Indian cities over a rolling 90-day IST window (with 45-day auto-extension, incremental catalog migration on boot, and `executemany` bulk seeding — not live airline/hotel feeds).
- **Trip Scope:** Single origin/destination round trips (or same-day one-way trips with `start_date == end_date`) per `trip_id`; multi-city legs require separate trips.
- **Flat Policies & Equal Split:** Refund/change policies are timing-independent; `split_costs` supports equal splitting only with the first traveller assumed as payer.
- **Text-Only Confirmations by Default:** `get_confirmation_text` returns plain text only. `send_confirmation_email` is optional (disabled by default via `EMAIL_ENABLED=false`) and returns the confirmation text as fallback.
- **Email Safety, Limits & Privacy:** When enabled (`EMAIL_PROVIDER=resend`, `EMAIL_API_KEY`, `EMAIL_FROM`, `EMAIL_TIMEOUT_SECONDS=4`), `send_confirmation_email` uses a fixed HTML-escaped template, validates single addresses (max 254 chars, no header-injection characters), enforces rate limits (`EMAIL_MAX_PER_TRIP=5`, `EMAIL_MAX_PER_RECIPIENT_24H=3`, `EMAIL_MAX_GLOBAL_PER_HOUR=60`, `EMAIL_DUPLICATE_WINDOW_SECONDS=600`), and logs only a SHA-256 hash + masked address (`j***@gmail.com`) without storing raw emails. **Note to check:** email providers such as Resend may restrict recipients (e.g., to your own account email) until a custom sender domain is verified—check your provider's current rules before enabling in production.
- **Single Worker + SQLite:** Must run with `workers=1` because `db.py` uses thread-local SQLite connections and a process-local `_write_lock`.

---

## Running Tests

```bash
# Full pytest suite (unit, concurrency, HTTP transport, MCP contract tests)
python -m pytest tests/ -v

# 20-run local finale regression
python scripts/finale_test.py --runs 20

# 50-run HTTP finale stress (5 parallel x 10 repeats)
python scripts/finale_stress2.py

# Verify a deployed public URL
python scripts/public_check.py --url https://<your-domain>
python scripts/finale_stress2.py --url https://<your-domain>/mcp --parallel 5 --repeats 10
```

---

## Deployment (Render / Docker)

The repository includes [Dockerfile](Dockerfile) and [render.yaml](render.yaml) configured for **1 worker process** (required because `db.py` uses thread-local SQLite connections and a process-local write lock) with a persistent disk at `/data`.

### Deploy on Render (Blueprint or Docker Web Service)
> **Important:** Free hosting tiers can sleep after inactivity (causing 30–50s cold starts) and use ephemeral storage that wipes SQLite data on restarts/redeploys. For the live finale deployment, use an **always-on plan** (e.g., Render Starter) with a **Persistent Disk mounted at `/data`**.

1. Push `Ojas37/tripmcp` to GitHub.
2. In Render, click **New → Blueprint** (or **New → Web Service → Docker**) and select `Ojas37/tripmcp`.
3. Confirm the persistent disk is mounted at `/data` (`1 GB` is plenty).
4. Set environment variables (see [.env.example](.env.example)):
   - `DB_PATH=/data/trippilot.db`
   - `HOST=0.0.0.0`
   - `PORT=8000`
   - `LOG_LEVEL=info`
   - `PUBLIC_DOMAIN=` *(leave empty to disable host-header protection, or set comma-separated primary/backup domains)*
   - `AUTO_RESET_ON_BOOT=false` *(set `true` only if you want every boot to wipe trips and reseed a clean demo DB)*
5. Health check path: `/health`.
6. Once live, verify from an outside network (e.g., phone hotspot):
   ```bash
   python scripts/public_check.py --url https://<your-service>.onrender.com
   ```

### Local Docker Run
```bash
docker build -t trippilot .
docker run -p 8000:8000 -v trippilot_data:/data trippilot
```
