"""
Public-URL verification script for TripPilot.

Checks:
1. Raw HTTP GET /health, POST /mcp, POST /mcp/ (tools/list) — status, latency, flags any http:// redirect.
2. fastmcp.Client connection — lists tools and runs the full finale flow once.
Prints PASS/FAIL per check and exits non-zero on any failure.

Usage:
    python scripts/public_check.py --url https://your-domain.onrender.com
"""
import argparse
import asyncio
import os
import sys
import time

import httpx
from fastmcp import Client

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from scripts.finale_stress2 import run_one_client


def _normalize_base(url: str) -> str:
    u = url.strip().rstrip("/")
    if u.endswith("/mcp"):
        u = u[:-4]
    return u


def check_raw_http(base: str) -> bool:
    ok_all = True
    headers = {"Accept": "application/json, text/event-stream"}
    rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}

    checks = [
        ("GET /health", "GET", f"{base}/health", None),
        ("POST /mcp", "POST", f"{base}/mcp", rpc),
        ("POST /mcp/", "POST", f"{base}/mcp/", rpc),
    ]

    for label, method, target, body in checks:
        t0 = time.time()
        try:
            r = httpx.request(
                method, target,
                headers=headers if body else None,
                json=body,
                timeout=10.0,
                follow_redirects=False,
            )
            ms = int((time.time() - t0) * 1000)
            loc = r.headers.get("location", "")
            has_http_redirect = loc.startswith("http://")
            passed = (r.status_code == 200) and not has_http_redirect
            status_str = "PASS" if passed else "FAIL"
            print(f"[{status_str}] {label:12s} -> status={r.status_code}, latency={ms}ms, redirect={loc or 'none'}")
            if has_http_redirect:
                print(f"       ERROR: insecure http:// redirect detected: {loc}")
            if not passed:
                ok_all = False
        except Exception as e:
            ms = int((time.time() - t0) * 1000)
            print(f"[FAIL] {label:12s} -> exception after {ms}ms: {e}")
            ok_all = False

    return ok_all


async def check_mcp_and_finale(base: str) -> bool:
    mcp_url = f"{base}/mcp"
    t0 = time.time()
    try:
        async with Client(mcp_url) as client:
            tools = await client.list_tools()
            ms = int((time.time() - t0) * 1000)
            passed_tools = len(tools) >= 19
            print(f"[{'PASS' if passed_tools else 'FAIL'}] MCP list_tools -> {len(tools)} tools in {ms}ms")
            if not passed_tools:
                return False

            t1 = time.time()
            await run_one_client(client, 0, "Mumbai", "Goa", 2, 60000, False)
            ms_fin = int((time.time() - t1) * 1000)
            print(f"[PASS] MCP full finale flow -> passed in {ms_fin}ms")
            return True
    except Exception as e:
        ms = int((time.time() - t0) * 1000)
        print(f"[FAIL] MCP client / finale flow failed after {ms}ms: {e}")
        return False


def main():
    parser = argparse.ArgumentParser(description="Verify a deployed TripPilot MCP endpoint.")
    parser.add_argument("--url", required=True, help="Base URL (e.g. https://trippilot-mcp.onrender.com)")
    args = parser.parse_args()

    base = _normalize_base(args.url)
    print(f"Checking TripPilot at {base} ...")
    http_ok = check_raw_http(base)
    mcp_ok = asyncio.run(check_mcp_and_finale(base))

    if http_ok and mcp_ok:
        print("ALL PUBLIC CHECKS PASSED")
        sys.exit(0)
    print("PUBLIC CHECK FAILED")
    sys.exit(1)


if __name__ == "__main__":
    main()
