"""
Regression tests for F-10: /mcp and /mcp/ without 307 redirect, permissive CORS, proxy headers.
"""
import os
import subprocess
import sys
import time

import httpx


def test_mcp_trailing_slash_and_cors(tmp_path):
    db_path = str(tmp_path / "http10.db")
    port = "8033"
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
    try:
        for _ in range(120):
            try:
                if httpx.get(f"http://127.0.0.1:{port}/health", timeout=2.0).status_code == 200:
                    break
            except Exception:
                time.sleep(0.25)

        headers = {
            "Accept": "application/json, text/event-stream",
            "Origin": "https://inspector.modelcontextprotocol.io",
        }
        payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}

        r1 = httpx.post(f"http://127.0.0.1:{port}/mcp", headers=headers, json=payload, timeout=5.0, follow_redirects=False)
        assert r1.status_code == 200
        assert r1.headers.get("access-control-allow-origin") == "*"

        r2 = httpx.post(f"http://127.0.0.1:{port}/mcp/", headers=headers, json=payload, timeout=5.0, follow_redirects=False)
        assert r2.status_code == 200, f"Expected 200 on /mcp/, got {r2.status_code} (location={r2.headers.get('location')})"

        r_opt = httpx.options(
            f"http://127.0.0.1:{port}/mcp",
            headers={
                "Origin": "https://inspector.modelcontextprotocol.io",
                "Access-Control-Request-Method": "POST",
            },
            timeout=5.0,
        )
        assert r_opt.status_code in (200, 204)
        assert r_opt.headers.get("access-control-allow-origin") == "*"
    finally:
        proc.terminate()
        proc.wait(timeout=5)
