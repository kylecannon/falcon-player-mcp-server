import json
import socket
import subprocess
import sys
import time

import httpx

from fpp_mcp.tools.registry import tool_names

HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_serve_http_lists_only_player_tools(fake_fpp):
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "fpp_mcp", "serve-http", "--host", "127.0.0.1", "--port", str(port)],
        env={"FPP_HOST": fake_fpp.address, "FPP_MCP_KEYCHAIN": "off"},
    )
    try:
        url = f"http://127.0.0.1:{port}/mcp"
        for _ in range(100):
            try:
                resp = httpx.post(url, headers=HEADERS, timeout=2,
                                  json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
                break
            except httpx.TransportError:
                time.sleep(0.1)
        else:
            raise AssertionError("serve-http did not start")
        assert resp.status_code == 200
        names = [t["name"] for t in resp.json()["result"]["tools"]]
        assert names == tool_names("player")
        assert "fpp_status" in names
        assert not set(names) & set(tool_names("local"))
    finally:
        proc.terminate()
        proc.wait(timeout=10)
