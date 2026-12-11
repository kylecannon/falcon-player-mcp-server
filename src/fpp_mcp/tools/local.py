"""Tools that need the xLights show folder on this Mac. They run only in the stdio server.

FPP_SHOW_DIR names the folder (default: Kyle's xLights 3D folder). Only reads happen there.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp.client import FppError
from fpp_mcp.compare import compare_folders, local_files
from fpp_mcp.config import show_folder
from fpp_mcp.connect import make_client
from fpp_mcp.tools.common import capped, dump, fpp_errors, read_clock
from fpp_mcp.tools.read import resolve_local
from fpp_mcp.tools.registry import tool

# ------------------------------------------------------------- compare


@tool("local", title="Compare show folder with FPP")
async def fpp_compare(
    local_dir: str, dir: str, pattern: str | None = None, host: str | None = None, verbose: bool = False
) -> str:
    """Is FPP up to date? Compares a folder in the show folder (absolute, or relative
    to it) with one FPP media folder (Sequences, Music, ...). Each local file is
    same, differs (size, or newer on disk) or missing on FPP; files only on FPP are
    listed too. `pattern` is a case-insensitive wildcard such as *.fseq applied to
    both sides. Rows are [name, reason, local bytes, FPP bytes]. verbose=true
    returns FPP's raw file list."""
    if not re.fullmatch(r"[A-Za-z0-9_]+", dir or ""):
        raise ToolError("The folder must be a plain FPP folder name such as Sequences or Music.")
    folder = resolve_local(local_dir, "local folder")
    if not folder.is_dir():
        raise ToolError(f"{local_dir!r} is not a folder.")
    with fpp_errors():
        client = make_client(host)
        raw = await client.get_json(f"/api/files/{dir}")
        if verbose:
            return dump(raw)
        files = raw.get("files") if isinstance(raw, dict) else raw
        if not isinstance(files, list):
            status = raw.get("status") if isinstance(raw, dict) else None
            raise ToolError(f"FPP at {client.host} has no folder {dir!r} ({status or 'unexpected reply'}).")
        clock = await read_clock(client)
    try:
        local = local_files(folder, pattern)
    except OSError as err:
        raise ToolError(f"Could not read {local_dir!r}: {err.strerror or err}.") from None
    result = compare_folders(local, files, clock, pattern)
    out: dict[str, Any] = {
        "local_dir": str(folder),
        "dir": dir,
        "up_to_date": result.up_to_date,
        "same_count": len(result.same),
        "differs": result.differs,
        "missing_on_fpp": result.missing_on_fpp,
        "only_on_fpp": result.only_on_fpp,
        "same": result.same,
    }
    return capped(out, [result.same, result.only_on_fpp, result.missing_on_fpp, result.differs])


# ------------------------------------------------------------- outputs

# FPP's universe `type` numbers (the Universe Outputs page, www/co-universes.php).
UNIVERSE_TYPES = {0: "E1.31 multicast", 1: "E1.31 unicast", 2: "Art-Net broadcast", 3: "Art-Net unicast",
                  4: "DDP raw", 5: "DDP one-based", 6: "KiNet v1", 7: "KiNet v2"}
# The /api/channel/output/{file} key for config/co-universes.json (www/config.php); a
# file name such as "co-universes" is not a key and FPP answers 200 "Invalid file".
OUTPUT_KEY = "universeOutputs"
# Types that repeat channelCount for each universeCount (UDPOutput.cpp, UniverseRangeFits).
REPEATING_TYPES = {0, 1, 2, 3, 6, 7, 9}


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def parse_outputs(doc: Any) -> list[list[Any]]:
    """Rows [type, address, start channel (1-based), channels] for each enabled output."""
    rows: list[list[Any]] = []
    entries = doc.get("channelOutputs") if isinstance(doc, dict) else None
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict) or not _int(entry.get("enabled", 1)):
            continue
        universes = entry.get("universes")
        if isinstance(universes, list):
            for u in universes:
                if isinstance(u, dict) and _int(u.get("active", 1)):
                    utype = _int(u.get("type"))
                    kind = UNIVERSE_TYPES.get(utype, f"type {u.get('type')}")
                    count = _int(u.get("channelCount"))
                    if utype in REPEATING_TYPES:
                        count *= max(1, _int(u.get("universeCount", 1)))
                    rows.append([kind, u.get("address") or "", _int(u.get("startChannel")), count])
        elif _int(entry.get("channelCount")):
            rows.append([str(entry.get("type", "output")), entry.get("address") or "", _int(entry.get("startChannel")) or 1,
                         _int(entry.get("channelCount"))])
    return rows


def xlights_channels(show: Path) -> tuple[int, list[list[Any]]]:
    """Total channels and [controller, ip, protocol, channels] rows from xlights_networks.xml."""
    try:
        root = ET.parse(show / "xlights_networks.xml").getroot()
    except OSError:
        raise ToolError(f"There is no xlights_networks.xml in the show folder {show}.") from None
    except ET.ParseError:
        raise ToolError(f"xlights_networks.xml in {show} is not valid XML.") from None
    rows: list[list[Any]] = []
    for ctl in root.iter("Controller"):
        if ctl.get("ActiveState") == "Inactive":
            continue
        count = sum(
            _int(n.get("MaxChannels")) for n in ctl.iter("network") if (n.get("Enabled") or "Yes").lower() != "no"
        )
        if count:
            rows.append([ctl.get("Name"), ctl.get("IP"), ctl.get("Protocol"), count])
    return sum(r[3] for r in rows), rows


@tool("local", title="FPP outputs vs xLights")
async def fpp_outputs(host: str | None = None, verbose: bool = False) -> str:
    """FPP's configured channel outputs (type, address, start channel, channel count)
    and whether their total matches the controllers in xlights_networks.xml in the
    show folder. A mismatch means FPP's output setup and xLights disagree.
    verbose=true returns FPP's raw output file."""
    show = show_folder()
    with fpp_errors():
        client = make_client(host)
        try:
            doc = await client.get_json(f"/api/channel/output/{OUTPUT_KEY}")
        except FppError as err:
            # Only a 404 for the output file itself means "no file"; the version check
            # can also report a 404, and that error must reach the user as it is.
            if f"has no /api/channel/output/{OUTPUT_KEY} (HTTP 404)" not in str(err):
                raise
            doc = None
    if not isinstance(doc, dict) or not isinstance(doc.get("channelOutputs"), list):
        raise ToolError(f"FPP at {client.host} has no universe output file (co-universes.json) with channel outputs.")
    if verbose:
        return dump(doc)
    outputs = parse_outputs(doc)
    fpp_total = sum(r[3] for r in outputs)
    xl_total, controllers = xlights_channels(show)
    out: dict[str, Any] = {
        "fpp_channels": fpp_total,
        "fpp_last_channel": max((r[2] + r[3] - 1 for r in outputs), default=0),
        "xlights_channels": xl_total,
        "matches": fpp_total == xl_total,
    }
    if fpp_total != xl_total:
        out["difference"] = fpp_total - xl_total
    out["output_cols"] = ["type", "address", "start", "channels"]
    out["outputs"] = outputs
    out["xlights_cols"] = ["controller", "ip", "protocol", "channels"]
    out["xlights_controllers"] = controllers
    return capped(out, [controllers, outputs])
