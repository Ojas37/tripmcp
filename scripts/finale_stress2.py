"""
HTTP Finale Stress Script — runs the full judge scenario over real Streamable HTTP /mcp.
Executes 10 repeats of 5 parallel flows (50 runs total) across varied routes, group sizes, and budgets.

Usage:
    python scripts/finale_stress2.py
    python scripts/finale_stress2.py --url https://your-domain/mcp
"""
import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import timedelta

import httpx
from fastmcp import Client

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import seed_start_date


async def run_one_client(
    c: Client,
    run_id: int,
    origin: str,
    dest: str,
    travellers: int,
    budget: int,
    expect_over: bool = False,
):
    start = seed_start_date() + timedelta(days=(run_id % 10))
    end = start + timedelta(days=4)

    async def call(tn: str, ag: dict) -> dict:
        r = await c.call_tool(tn, ag, raise_on_error=False)
        return json.loads(r.content[0].text)

    r = await call("create_trip", {
        "origin": origin,
        "destination": dest,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "budget": budget,
        "traveller_count": travellers,
        "likes": ["beaches"],
        "dislikes": ["early_flights"],
    })
    assert r["ok"], f"create_trip failed: {r}"
    tid = r["data"]["trip_id"]

    fls = await call("search_flights", {
        "trip_id": tid,
        "origin": origin,
        "destination": dest,
        "date": start.isoformat(),
    })
    assert fls["ok"] and fls["data"]["count"] > 0, f"no flights: {fls}"
    fl_id = fls["data"]["flights"][0]["id"]

    sts = await call("search_stays", {
        "trip_id": tid,
        "city": dest,
        "check_in": start.isoformat(),
        "check_out": end.isoformat(),
    })
    assert sts["ok"] and sts["data"]["count"] > 0, f"no stays: {sts}"
    st_list = sts["data"]["stays"]
    st_id = st_list[0]["id"]

    if fls["data"]["count"] >= 2:
        cmp_res = await call("compare_options", {
            "trip_id": tid,
            "item_ids": [fls["data"]["flights"][0]["id"], fls["data"]["flights"][1]["id"]],
        })
        assert cmp_res["ok"], f"compare failed: {cmp_res}"

    bk_fl = await call("book_item", {"trip_id": tid, "item_id": fl_id, "date": start.isoformat()})
    if expect_over and not bk_fl["ok"] and bk_fl.get("error_code") == "OVER_BUDGET":
        return {"run": run_id, "ok": True}
    assert bk_fl["ok"] and bk_fl["budget"]["balanced"], f"book flight failed: {bk_fl}"

    bk_st = await call("book_item", {
        "trip_id": tid,
        "item_id": st_id,
        "check_in": start.isoformat(),
        "check_out": end.isoformat(),
    })
    if expect_over and not bk_st["ok"] and bk_st.get("error_code") == "OVER_BUDGET":
        return {"run": run_id, "ok": True}
    assert bk_st["ok"] and bk_st["budget"]["balanced"], f"book stay failed: {bk_st}"

    cheaper = [s for s in st_list if s["total_price"] < st_list[0]["total_price"]]
    st_bk_id = bk_st["data"]["id"]
    for alt_stay in cheaper:
        ch_st = await call("change_booking", {
            "trip_id": tid,
            "booking_id": st_bk_id,
            "new_item_id": alt_stay["id"],
            "new_check_in": start.isoformat(),
            "new_check_out": end.isoformat(),
        })
        if ch_st["ok"]:
            assert ch_st["budget"]["balanced"], f"change stay imbalanced: {ch_st}"
            st_bk_id = ch_st["data"]["new_booking_id"]
            break
        assert ch_st.get("error_code") == "SOLD_OUT" and ch_st["budget"]["balanced"], f"change stay failed: {ch_st}"

    acts = await call("search_activities", {"trip_id": tid, "city": dest})
    assert acts["ok"] and acts["data"]["count"] > 0
    bk_ac = await call("book_item", {
        "trip_id": tid,
        "item_id": acts["data"]["activities"][0]["id"],
        "date": (start + timedelta(days=1)).isoformat(),
    })
    if expect_over and not bk_ac["ok"] and bk_ac.get("error_code") == "OVER_BUDGET":
        return {"run": run_id, "ok": True}
    assert bk_ac["ok"] and bk_ac["budget"]["balanced"], f"book act failed: {bk_ac}"

    new_start = start + timedelta(days=1)
    new_end = end + timedelta(days=1)
    fls2 = await call("search_flights", {
        "trip_id": tid,
        "origin": origin,
        "destination": dest,
        "date": new_start.isoformat(),
    })
    ch_fl = await call("change_booking", {
        "trip_id": tid,
        "booking_id": bk_fl["data"]["id"],
        "new_item_id": fls2["data"]["flights"][0]["id"],
        "new_date": new_start.isoformat(),
    })
    if expect_over and not ch_fl["ok"] and ch_fl.get("error_code") == "OVER_BUDGET":
        return {"run": run_id, "ok": True}
    assert ch_fl["ok"] and ch_fl["budget"]["balanced"], f"move flight failed: {ch_fl}"

    ch_st2 = await call("change_booking", {
        "trip_id": tid,
        "booking_id": st_bk_id,
        "new_check_in": new_start.isoformat(),
        "new_check_out": new_end.isoformat(),
    })
    assert ch_st2["ok"] and ch_st2["budget"]["balanced"], f"move stay failed: {ch_st2}"

    cn_ac = await call("cancel_booking", {"trip_id": tid, "booking_id": bk_ac["data"]["id"]})
    assert cn_ac["ok"] and cn_ac["budget"]["balanced"], f"cancel act failed: {cn_ac}"

    sm = await call("get_trip_summary", {"trip_id": tid})
    assert sm["ok"] and sm["budget"]["balanced"]
    assert sm["budget"]["total"] == sm["budget"]["spent"] + sm["budget"]["remaining"]

    rs = await call("reset_trip", {"trip_id": tid})
    assert rs["ok"] and rs["budget"]["spent"] == 0 and rs["budget"]["balanced"]
    return {"run": run_id, "ok": True}


async def run_stress(url: str, repeats: int = 10, parallel: int = 5) -> bool:
    scenarios = [
        ("Mumbai", "Goa", 2, 60000, False),
        ("Delhi", "Jaipur", 1, 40000, False),
        ("Bengaluru", "Kochi", 6, 180000, False),
        ("Mumbai", "Udaipur", 2, 5000, True),
    ]
    passed = 0
    failed = []
    t0 = time.time()

    async def worker(run_id: int):
        o, d, tr, bg, ov = scenarios[run_id % len(scenarios)]
        async with Client(url) as c:
            return await run_one_client(c, run_id, o, d, tr, bg, ov)

    for rep in range(repeats):
        batch = await asyncio.gather(
            *(worker(rep * parallel + j) for j in range(parallel)),
            return_exceptions=True,
        )
        for j, res in enumerate(batch):
            rid = rep * parallel + j
            if isinstance(res, Exception):
                failed.append((rid, repr(res)))
            else:
                passed += 1

    dt = time.time() - t0
    total = repeats * parallel
    print(f"FINALE HTTP STRESS ({total} runs = {parallel} parallel x {repeats} repeats) in {dt:.2f}s: passed={passed}/{total}, failed={len(failed)}")
    for idx, err in failed[:5]:
        print(f"  FAIL run {idx}: {err}")
    return len(failed) == 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", type=str, default="")
    parser.add_argument("--repeats", type=int, default=10)
    parser.add_argument("--parallel", type=int, default=5)
    args = parser.parse_args()

    if args.url:
        ok = asyncio.run(run_stress(args.url, args.repeats, args.parallel))
        sys.exit(0 if ok else 1)

    tmp_dir = tempfile.mkdtemp(prefix="trippilot_stress_")
    env = os.environ.copy()
    env["DB_PATH"] = os.path.join(tmp_dir, "stress.db")
    env["PORT"] = "8032"
    env["HOST"] = "127.0.0.1"
    proc = subprocess.Popen(
        [sys.executable, os.path.join(os.path.dirname(os.path.dirname(__file__)), "server.py")],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(120):
            try:
                if httpx.get("http://127.0.0.1:8032/health", timeout=2.0).status_code == 200:
                    break
            except Exception:
                time.sleep(0.25)
        ok = asyncio.run(run_stress("http://127.0.0.1:8032/mcp", args.repeats, args.parallel))
        sys.exit(0 if ok else 1)
    finally:
        proc.terminate()
        proc.wait(timeout=5)


if __name__ == "__main__":
    main()
