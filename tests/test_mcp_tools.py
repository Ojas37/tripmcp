"""
Contract tests for MCP tools via FastMCP Client (in-memory transport).
Verifies every P0/P1/P2 tool works through MCP protocol and returns the standard envelope.
"""
import asyncio
import json
from datetime import timedelta
from fastmcp import Client

import server
from helpers import seed_start_date


def test_mcp_full_lifecycle():
    asyncio.run(_run_mcp_full_lifecycle())


async def _run_mcp_full_lifecycle():
    start = seed_start_date()
    end = start + timedelta(days=4)

    async with Client(server.mcp) as client:
        # 1. List tools
        tools = await client.list_tools()
        tool_names = {t.name for t in tools}
        assert "create_trip" in tool_names
        assert "get_trip_summary" in tool_names
        assert "reset_trip" in tool_names

        # 2. Health & capabilities
        res = await client.call_tool("health_check", {})
        health = json.loads(res.content[0].text)
        assert health["ok"] is True
        assert health["data"]["status"] == "healthy"

        res = await client.call_tool("describe_capabilities", {})
        caps = json.loads(res.content[0].text)
        assert caps["ok"] is True
        assert "BOM" in caps["data"]["supported_cities"]

        # 3. Create trip
        res = await client.call_tool("create_trip", {
            "origin": "Mumbai",
            "destination": "Goa",
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "budget": 60000,
            "traveller_count": 2,
            "likes": ["beaches"],
            "dislikes": ["early_flights"],
        })
        trip = json.loads(res.content[0].text)
        assert trip["ok"] is True
        trip_id = trip["data"]["trip_id"]
        assert trip["budget"]["balanced"] is True

        # 4. Search flights & stays
        res = await client.call_tool("search_flights", {
            "trip_id": trip_id,
            "origin": "Mumbai",
            "destination": "Goa",
            "date": start.isoformat(),
        })
        fl_res = json.loads(res.content[0].text)
        assert fl_res["ok"] is True
        flight_id = fl_res["data"]["flights"][0]["id"]

        # 5. Book flight
        res = await client.call_tool("book_item", {
            "trip_id": trip_id,
            "item_id": flight_id,
            "date": start.isoformat(),
        })
        bk_res = json.loads(res.content[0].text)
        assert bk_res["ok"] is True
        booking_id = bk_res["data"]["id"]
        assert bk_res["budget"]["balanced"] is True

        # 6. Get confirmation text (P2)
        res = await client.call_tool("get_confirmation_text", {
            "trip_id": trip_id,
            "booking_id": booking_id,
        })
        conf = json.loads(res.content[0].text)
        assert conf["ok"] is True
        assert booking_id in conf["data"]["confirmation_text"]

        # 7. Cancel twice (idempotency)
        res = await client.call_tool("cancel_booking", {
            "trip_id": trip_id,
            "booking_id": booking_id,
        })
        c1 = json.loads(res.content[0].text)
        assert c1["ok"] is True
        assert c1["budget"]["balanced"] is True

        res = await client.call_tool("cancel_booking", {
            "trip_id": trip_id,
            "booking_id": booking_id,
        })
        c2 = json.loads(res.content[0].text)
        assert c2["ok"] is False
        assert c2["error_code"] == "ALREADY_CANCELLED"

        # 8. Trip summary & reset
        res = await client.call_tool("get_trip_summary", {"trip_id": trip_id})
        summary = json.loads(res.content[0].text)
        assert summary["ok"] is True
        assert summary["budget"]["balanced"] is True

        res = await client.call_tool("reset_trip", {"trip_id": trip_id})
        rst = json.loads(res.content[0].text)
        assert rst["ok"] is True
        assert rst["budget"]["spent"] == 0
