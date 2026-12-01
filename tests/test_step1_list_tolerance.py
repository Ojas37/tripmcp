"""
Regression tests for STEP 1: str | list[str] | None list field tolerance across MCP tools.
"""
import asyncio
import json
from datetime import timedelta
from fastmcp import Client

import server
from helpers import seed_start_date


def test_list_field_tolerance_all_tools():
    start = seed_start_date()
    end = start + timedelta(days=3)

    async def run():
        async with Client(server.mcp) as c:
            # 1. create_trip with plain string, comma-separated string, list, JSON string, None
            r_plain = json.loads((await c.call_tool("create_trip", {
                "origin": "Mumbai", "destination": "Goa",
                "start_date": start.isoformat(), "end_date": end.isoformat(),
                "budget": 60000, "likes": "beaches", "dislikes": None,
            })).content[0].text)
            assert r_plain["ok"] is True
            assert r_plain["data"]["preferences"]["likes"] == ["beaches"]
            tid = r_plain["data"]["trip_id"]

            r_csv = json.loads((await c.call_tool("create_trip", {
                "origin": "Mumbai", "destination": "Goa",
                "start_date": start.isoformat(), "end_date": end.isoformat(),
                "budget": 60000, "likes": "beaches, culture", "dislikes": '["early_flights","budget"]',
            })).content[0].text)
            assert r_csv["ok"] is True
            assert r_csv["data"]["preferences"]["likes"] == ["beaches", "culture"]
            assert r_csv["data"]["preferences"]["dislikes"] == ["early_flights", "budget"]

            # 2. update_trip with list, comma-separated, JSON string, None
            u1 = json.loads((await c.call_tool("update_trip", {
                "trip_id": tid, "likes": "nature, food", "dislikes": ["early_flights"],
            })).content[0].text)
            assert u1["ok"] is True
            assert u1["data"]["preferences"]["likes"] == ["nature", "food"]

            # 3. add_traveller with plain string, comma-separated, list, None
            t1 = json.loads((await c.call_tool("add_traveller", {
                "trip_id": tid, "name": "Ravi", "likes": "beaches", "dislikes": None,
            })).content[0].text)
            assert t1["ok"] is True
            assert t1["data"]["preferences"]["likes"] == ["beaches"]
            tv_id = t1["data"]["traveller_id"]

            t2 = json.loads((await c.call_tool("add_traveller", {
                "trip_id": tid, "name": "Asha", "likes": ["culture", "food"], "dislikes": '["early_flights"]',
            })).content[0].text)
            assert t2["ok"] is True
            assert t2["data"]["preferences"]["dislikes"] == ["early_flights"]

            # 4. set_traveller_preferences with comma-separated, plain, list, None
            s1 = json.loads((await c.call_tool("set_traveller_preferences", {
                "trip_id": tid, "traveller_id": tv_id, "likes": "water_sports, beaches", "dislikes": "early_flights",
            })).content[0].text)
            assert s1["ok"] is True
            assert s1["data"]["preferences"]["likes"] == ["water_sports", "beaches"]
            assert s1["data"]["preferences"]["dislikes"] == ["early_flights"]

            # 5. compare_options with list, comma-separated string, JSON string, None
            fls = json.loads((await c.call_tool("search_flights", {
                "trip_id": tid, "origin": "Mumbai", "destination": "Goa", "date": start.isoformat(),
            })).content[0].text)
            id1, id2 = fls["data"]["flights"][0]["id"], fls["data"]["flights"][1]["id"]

            c_list = json.loads((await c.call_tool("compare_options", {"trip_id": tid, "item_ids": [id1, id2]})).content[0].text)
            assert c_list["ok"] is True

            c_csv = json.loads((await c.call_tool("compare_options", {"trip_id": tid, "item_ids": f"{id1}, {id2}"})).content[0].text)
            assert c_csv["ok"] is True

            c_json = json.loads((await c.call_tool("compare_options", {"trip_id": tid, "item_ids": json.dumps([id1, id2])})).content[0].text)
            assert c_json["ok"] is True

            c_none = json.loads((await c.call_tool("compare_options", {"trip_id": tid, "item_ids": None})).content[0].text)
            assert c_none["ok"] is False
            assert c_none["error_code"] == "VALIDATION_ERROR"

    asyncio.run(run())
