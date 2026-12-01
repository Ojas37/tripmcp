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

## MCP Tools (22 Total)

### P0 Core (17 tools)

| Tool | Purpose |
|---|---|
| `health_check` | Server status, DB health, supported cities, uptime |
| `describe_capabilities` | Supported cities, 120-day IST date window, pricing/refund/change policies |
| `create_trip` | Create a trip (`origin`, `destination`, dates, `budget`, `traveller_count`, `likes`, `dislikes`) |
| `update_trip` | Update budget, dates, or preferences (warns on over-budget or out-of-date bookings) |
| `search_flights` | Ranked flights with 0–100 score, tags, plain-English `reason`, and `group_fit` |
| `search_stays` | Ranked stays with room rule (`ceil(travellers/2)`), score, `reason`, and `group_fit` |
| `search_activities` | Ranked activities by city/category/date with score, `reason`, and `group_fit` |
| `compare_options` | Side-by-side comparison of 2–4 same-type items |
| `book_item` | Book flight/stay/activity with route/city/date/inventory/budget guards |
| `change_booking` | Atomic swap or date move (auto-resolves same-airline flight on `new_date`) |
| `cancel_booking` | Policy-based refund + inventory release (idempotent `ALREADY_CANCELLED`) |
| `shift_trip` | Atomically move trip dates and all active bookings by `N` days (full rollback on failure) |
| `get_booking` | Inspect one booking and its ledger entries |
| `get_trip_summary` | Full trip details, active/cancelled bookings, itinerary, and budget reconciliation |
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

### P2 Optional (1 tool)

| Tool | Purpose |
|---|---|
| `get_confirmation_text` | Plain-text booking confirmation (sends no email) |

---

## Budget, Ledger & Policies

- **Integer Rupees Only:** No floating-point money values anywhere.
- **Append-Only Ledger:** Every `charge`, `refund`, and `fee` is appended to `ledger_entries`.
- **Reconciliation on Every Response:** `total = spent + remaining`, cross-checked against `active bookings + unrefunded cancelled/replaced fees + change fees` (`balanced: true`).
- **Cancellation Refunds:** Flights `80%` · Stays `90%` · Activities `100%`.
- **Change Fees:** Flights `₹500/traveller` + fare difference · Stays `₹0` (price diff only) · Activities `₹0`.
- **Room Rule:** 1 room per 2 guests (`ceil(traveller_count / 2)`).
- **Supported Cities:** Mumbai (`BOM`), Delhi (`DEL`), Bengaluru (`BLR`), Goa (`GOI`), Jaipur (`JAI`), Kochi (`COK`), Udaipur (`UDR`), Manali (`MNL`), plus aliases (`Bombay`, `Bangalore`, `Panaji`, `Panjim`, `North Goa`, `South Goa`, `Cochin`, `Ernakulam`, `New Delhi`).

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
