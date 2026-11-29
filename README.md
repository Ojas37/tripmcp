# TripPilot

**AI-powered, screenless travel booking server for SEED Hackathon 2026 — Sub-theme 01: No Screens.**

A judge connects their AI assistant to the MCP endpoint and plans, books, changes and cancels a full trip by talking — no UI, no screens.

## MCP Endpoint

```
https://your-domain.com/mcp
```

Transport: Streamable HTTP · No auth required

## Quick Start (Local)

```bash
pip install -r requirements.txt
python server.py
```

Server starts at `http://localhost:8000/mcp`

## Project Structure

```
server.py            ← FastMCP tools (thin wrappers)
config.py            ← All constants, pricing policy, error codes
models.py            ← Pydantic response envelope
db.py                ← SQLite connection, WAL, atomic transactions
seed.py              ← Deterministic seed data (8 cities, 120 days)
helpers.py           ← format_inr(), date helpers, ID generation
services/
  trip.py            ← Trip CRUD
  search.py          ← Search + recommendation scoring
  booking.py         ← Book / change / cancel (atomic)
  ledger.py          ← Append-only ledger, budget guard, reconciliation
  itinerary.py       ← Day-by-day schedule builder
  split.py           ← P1: group cost splitting
tests/               ← Unit and integration tests
scripts/
  finale_test.py     ← Automated finale regression script
```

## MCP Tools (P0)

| Tool | Purpose |
|------|---------|
| `create_trip` | Create a trip with budget, dates, preferences |
| `update_trip` | Update budget, dates, or preferences |
| `search_flights` | Search flights with scoring and reasons |
| `search_stays` | Search hotels with scoring and reasons |
| `search_activities` | Search activities with scoring and reasons |
| `compare_options` | Compare 2–4 items side by side |
| `book_item` | Book a flight, stay, or activity |
| `change_booking` | Swap item or move dates (atomic) |
| `cancel_booking` | Cancel with policy-based refund |
| `get_booking` | Get one booking's details |
| `get_trip_summary` | Full summary + budget reconciliation |
| `get_itinerary` | Day-by-day itinerary |
| `get_budget_status` | Quick budget check |
| `describe_capabilities` | Server capabilities and policies |
| `reset_trip` | Reset a single trip for demo |
| `health_check` | Server health |

## Tests

```bash
pytest tests/ -v
python scripts/finale_test.py --runs 20
```

## Deployment (Docker)

```bash
docker build -t trippilot .
docker run -p 8000:8000 -v trippilot_data:/data trippilot
```

## Financial Design

- All money: **integer rupees** (no floats, ever)
- **Append-only ledger**: charges, refunds, fees — never edited
- **Reconciliation on every response**: `total = spent + remaining`
- **Budget guard**: server rejects over-budget bookings (not the AI)
- **Atomic changes**: refund old + charge new + fee in one transaction

## Supported Cities

Mumbai · Delhi · Bengaluru · Goa · Jaipur · Kochi · Udaipur · Manali
