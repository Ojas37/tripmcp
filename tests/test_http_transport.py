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

        # Proxy headers on POST /mcp/ must return 200 without http:// redirect
        r_proxy = httpx.post(
            f"http://127.0.0.1:{port}/mcp/",
            headers={
                **headers,
                "X-Forwarded-Proto": "https",
                "X-Forwarded-Host": "public.example.com",
            },
            json=payload,
            timeout=5.0,
            follow_redirects=False,
        )
        assert r_proxy.status_code == 200
        assert not (r_proxy.headers.get("location") or "").startswith("http://")

        # Unexpected Host header when PUBLIC_DOMAIN is unset must not return 403 or 421
        r_host = httpx.post(
            f"http://127.0.0.1:{port}/mcp",
            headers={**headers, "Host": "unexpected-judge-host.example.com"},
            json=payload,
            timeout=5.0,
        )
        assert r_host.status_code == 200
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_public_domain_comma_separated_and_platform_default(tmp_path):
    db_path = str(tmp_path / "http10_pub.db")
    port = "8034"
    env = os.environ.copy()
    env["DB_PATH"] = db_path
    env["PORT"] = port
    env["HOST"] = "127.0.0.1"
    env["PUBLIC_DOMAIN"] = "primary.example.com, backup.example.com"
    env["RENDER_EXTERNAL_HOSTNAME"] = "trippilot.onrender.com"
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

        payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        for host in ("primary.example.com", "backup.example.com", "trippilot.onrender.com"):
            r = httpx.post(
                f"http://127.0.0.1:{port}/mcp",
                headers={"Accept": "application/json, text/event-stream", "Host": host},
                json=payload,
                timeout=5.0,
            )
            assert r.status_code == 200, f"Host {host} got {r.status_code}"
    finally:
        proc.terminate()
        proc.wait(timeout=5)
