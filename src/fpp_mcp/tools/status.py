"""fpp_status: what is playing and what is next, on one compact screen."""

from __future__ import annotations

import json
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp.client import FppClient, FppError
from fpp_mcp.config import Settings
from fpp_mcp.tools.registry import tool


def _fmt_time(seconds: Any) -> str | None:
    try:
        s = int(float(seconds))
    except (TypeError, ValueError):
        return None
    return f"{s // 60}:{s % 60:02d}"


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def compact_status(raw: dict[str, Any]) -> dict[str, Any]:
    adv = raw.get("advancedView") or {}
    state = _text(raw.get("status_name")) or "unknown"
    out: dict[str, Any] = {
        "version": adv.get("Version") or raw.get("version"),
        "mode": raw.get("mode_name"),
        "state": state,
    }
    if state == "playing":
        cur = raw.get("current_playlist") or {}
        item: dict[str, Any] = {
            "playlist": _text(cur.get("playlist")) or None,
            "item": f"{cur.get('index')}/{cur.get('count')}" if cur.get("index") else None,
            "sequence": _text(raw.get("current_sequence")) or None,
            "elapsed": _fmt_time(raw.get("seconds_played")),
            "remaining": _fmt_time(raw.get("seconds_remaining")),
        }
        out["playing"] = {k: v for k, v in item.items() if v is not None}
    nxt = raw.get("next_playlist") or {}
    sched = raw.get("scheduler") or {}
    sched_next = sched.get("nextPlaylist") or {}
    name = _text(sched_next.get("playlist")) or _text(nxt.get("playlist"))
    when = _text(sched_next.get("scheduledStartTimeStr")) or _text(nxt.get("start_time"))
    if name and name != "No Playlist Scheduled":
        out["next"] = f"{name} at {when}" if when else name
    out["volume"] = raw.get("volume")
    tm = raw.get("testMode")
    on = tm.get("enabled") if isinstance(tm, dict) else tm
    out["test_mode"] = str(on).lower() in ("1", "true", "on")
    ranges = adv.get("channelRanges")
    if ranges:
        out["channels"] = ranges
    up = raw.get("uptimeTotalSeconds")
    if up is not None:
        try:
            out["uptime"] = f"{int(float(up)) // 3600}h"
        except (TypeError, ValueError):
            pass
    out["warnings"] = [str(w) for w in (raw.get("warnings") or [])][:5]
    return {k: v for k, v in out.items() if v is not None}


@tool("player", title="FPP status")
async def fpp_status(host: str | None = None, verbose: bool = False) -> str:
    """What the player is doing now: version, mode, playing or idle, playlist and
    item with elapsed and remaining time, next scheduled playlist, volume, test
    mode, channel range, uptime and warnings. verbose=true returns FPP's raw reply."""
    s = Settings.from_env()
    client = FppClient(host or s.host, s.timeout)
    try:
        raw = await client.get_json("/api/fppd/status")
    except FppError as err:
        raise ToolError(str(err)) from None
    if verbose:
        return json.dumps(raw)
    if not isinstance(raw, dict):
        raise ToolError(f"FPP at {client.host} returned an unexpected status reply; check the player's version.")
    return json.dumps(compact_status(raw), separators=(",", ":"))
