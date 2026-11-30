"""
Regression tests for F-01: concurrency safety under 25 concurrent HTTP clients
and 5 parallel finale flows.
"""
import asyncio
import json
import os
import subprocess
import sys
import time
from datetime import timedelta

import httpx

from config import seed_start_date


def _start_test_server(db_path: str, port: str):
    env = os.environ.copy()
    env["DB_PATH"] = db_path
    env["PORT"] = port
    env["HOST"] = "127.0.0.1"
    proc = subprocess.Popen(
        [sys.executable, "server.py"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(120):
        try:
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=2.0).status_code == 200:
                return proc
        except Exception:
            time.sleep(0.25)
    proc.terminate()
    raise RuntimeError("Server failed to start for concurrency test")


def test_25_concurrent_http_flows(tmp_path):
    """25 concurrent HTTP clients creating, searching, booking, cancelling must have 0 errors."""
    db_path = str(tmp_path / "conc25.db")
    port = "8031"
    proc = _start_test_server(db_path, port)
    mcp_url = f"http://127.0.0.1:{port}/mcp"
    start = seed_start_date()
    end = start + timedelta(days=4)

    async def run_all():
        errors = []
        trip_ids = []

        async def worker(idx: int):
            async with httpx.AsyncClient() as ac:
                async def call(tn, ag):
                    r = await ac.post(
                        mcp_url,
                        headers={"Accept": "application/json, text/event-stream"},
                        json={
                            "jsonrpc": "2.0",
                            "id": idx,
                            "method": "tools/call",
                            "params": {"name": tn, "arguments": ag},
                        },
                        timeout=15.0,
                    )
                    return json.loads(r.json()["result"]["content"][0]["text"])

                try:
                    w_start = start + timedelta(days=idx % 5)
                    w_end = w_start + timedelta(days=4)
                    d1 = await call("create_trip", {
                        "origin": "Mumbai",
                        "destination": "Goa",
                        "start_date": w_start.isoformat(),
                        "end_date": w_end.isoformat(),
                        "budget": 60000,
                        "traveller_count": 2,
                    })
                    if not d1["ok"]:
                        errors.append((idx, "create_trip", d1))
                        return
                    tid = d1["data"]["trip_id"]
                    trip_ids.append(tid)

                    d2 = await call("search_flights", {
                        "trip_id": tid,
                        "origin": "Mumbai",
                        "destination": "Goa",
                        "date": w_start.isoformat(),
                    })
                    fl_id = d2["data"]["flights"][idx % len(d2["data"]["flights"])]["id"]

                    d3 = await call("book_item", {"trip_id": tid, "item_id": fl_id, "date": w_start.isoformat()})
                    if not d3["ok"] or not d3["budget"]["balanced"]:
                        errors.append((idx, "book_item", d3))
                        return

                    d4 = await call("cancel_booking", {"trip_id": tid, "booking_id": d3["data"]["id"]})
                    if not d4["ok"] or not d4["budget"]["balanced"]:
                        errors.append((idx, "cancel_booking", d4))
                except Exception as e:
                    errors.append((idx, "exception", repr(e)))

        await asyncio.gather(*(worker(i) for i in range(25)))
        assert errors == [], f"Concurrent errors: {errors[:3]}"
        assert len(trip_ids) == 25
        assert len(set(trip_ids)) == 25, "Duplicate trip IDs generated"

    try:
        asyncio.run(run_all())
    finally:
        proc.terminate()
        proc.wait(timeout=5)
