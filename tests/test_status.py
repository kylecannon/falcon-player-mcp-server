import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def _params(host: str, **extra: str) -> StdioServerParameters:
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "fpp_mcp"],
        env={"FPP_HOST": host, "FPP_TIMEOUT": "3", **extra},
    )


async def _call(host: str, args: dict | None = None, **env: str):
    async with stdio_client(_params(host, **env)) as (r, w):
        async with ClientSession(r, w) as session:
            await session.initialize()
            tools = await session.list_tools()
            result = await session.call_tool("fpp_status", args or {})
            return tools, result


async def test_compact_status_over_stdio_under_1kb(fake_fpp):
    tools, result = await _call(fake_fpp.address)
    assert "fpp_status" in [t.name for t in tools.tools]
    text = result.content[0].text
    assert not result.is_error
    assert len(text.encode()) < 1024
    data = json.loads(text)
    assert data["state"] == "playing"
    assert data["playing"]["playlist"] == "Upbeat Christmas"
    assert data["playing"]["sequence"].endswith("Carol of the Bells.fseq")
    assert data["playing"]["elapsed"] == "0:42" and data["playing"]["remaining"] == "2:04"
    assert "04:43 PM" in data["next"]
    assert data["volume"] == 70 and data["test_mode"] is False
    assert data["version"] == "10.4" and data["channels"] == "0-7700"
    assert "interfaces" not in data


async def test_verbose_returns_raw_reply(fake_fpp):
    _, result = await _call(fake_fpp.address, {"verbose": True})
    raw = json.loads(result.content[0].text)
    assert "interfaces" in raw and raw["status_name"] == "playing"
    assert len(result.content[0].text) > 1024


async def test_idle_status_has_no_playing_block(fake_fpp):
    fake_fpp.set_reply("GET", "/api/fppd/status", {"status_name": "idle", "mode_name": "player", "volume": 50})
    _, result = await _call(fake_fpp.address)
    data = json.loads(result.content[0].text)
    assert data["state"] == "idle" and "playing" not in data
    assert ("GET", "/api/fppd/status") in fake_fpp.requests


async def test_refuses_fpp_below_8(fake_fpp):
    fake_fpp.set_reply("GET", "/api/fppd/version", {"version": "7.5", "majorVersion": 7})
    _, result = await _call(fake_fpp.address)
    assert result.is_error and "needs FPP 8 or later" in result.content[0].text


async def test_unreachable_address_fails_within_timeout_with_one_sentence(fake_fpp):
    import time

    fake_fpp.hang_seconds = 10
    start = time.monotonic()
    _, result = await _call(fake_fpp.address, FPP_TIMEOUT="1")
    assert time.monotonic() - start < 6
    text = result.content[0].text
    assert result.is_error and "\n" not in text and "Traceback" not in text
    assert "did not answer" in text and text.endswith(".")
